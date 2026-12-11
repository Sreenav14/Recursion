"""Freeze a bounded, training-selected MovieLens cohort without exposing targets.

Callers store development and final holdout labels separately from guest packets.
This module never downloads, publishes, or sends dataset rows to a model.
"""
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
import json
from zipfile import ZipFile

TRAIN_END = int(datetime(1998,2,1,tzinfo=timezone.utc).timestamp())
DEV_END = int(datetime(1998,3,1,tzinfo=timezone.utc).timestamp())
USERS, ITEMS, PAIRS = 12, 64, 180
MAX_BYTES = 4096


def _canonical(value):
    return json.dumps(value,sort_keys=True,separators=(",",":"),allow_nan=False).encode("ascii")


def _sha(data):
    return sha256(data).hexdigest()


@dataclass(frozen=True)
class FrozenPilot:
    public_development: bytes
    public_holdout: bytes
    development_labels: tuple
    holdout_labels: tuple
    source_archive_sha256: str
    source_rows_sha256: str
    training_sha256: str


def parse_archive(source):
    archive_digest=sha256()
    with open(source,"rb") as file:
        while chunk:=file.read(64*1024):
            archive_digest.update(chunk)
            if file.tell()>8*1024**2:
                raise ValueError("Archive exceeds the pilot bound")
    with ZipFile(source) as archive:
        item=archive.getinfo("ml-100k/u.data")
        if not 0 < item.file_size <= 4*1024**2:
            raise ValueError("Unexpected source row length")
        with archive.open(item) as stream:
            data=stream.read(4*1024**2+1)
    if len(data)!=item.file_size:
        raise ValueError("Unexpected rating file payload")
    result=[]
    for line in data.splitlines():
        uid,iid,rating,ts=map(int,line.split(b"\t"))
        if not (1<=uid<=943 and 1<=iid<=1682 and 1<=rating<=5 and 874000000<=ts<=893300000):
            raise ValueError("Unexpected rating file row")
        result.append((uid,iid,rating,ts))
    if len(result)!=100000:
        raise ValueError("Expected the versioned MovieLens 100K ratings release")
    return result,archive_digest.hexdigest(),_sha(data)


def freeze_events(events, *, archive_sha256, rows_sha256):
    """Select entities and all feature history strictly from the training window."""
    train=[r for r in events if r[3]<TRAIN_END]
    item_counts=Counter(i for _,i,r,_ in train if r>=4)
    catalog=sorted(sorted(item_counts,key=lambda i:(-item_counts[i],i))[:ITEMS])
    item_map={i:j for j,i in enumerate(catalog)}
    user_counts=Counter(u for u,i,r,_ in train if i in item_map and r>=4)
    users=sorted(sorted(user_counts,key=lambda u:(-user_counts[u],u))[:USERS])
    user_map={u:j for j,u in enumerate(users)}
    if len(catalog)<50 or not users:
        raise ValueError("Insufficient training-only support for the bounded cohort")
    seen=defaultdict(set)
    positives=defaultdict(set)
    for u,i,r,t in train:
        if u in user_map and i in item_map:
            seen[u].add(item_map[i])
            if r>=4:
                positives[u].add((t,item_map[i]))
    # Cap each user's positive training contribution without consulting held-out data.
    limit=max(1,PAIRS//len(users))
    pairs=[]
    for u in users:
        keep={i for _,i in sorted(positives[u],reverse=True)[:limit]}
        pairs.extend([user_map[u],i] for i in sorted(keep))
    def fold(start,end):
        labels=defaultdict(set)
        # Fixed train history, train catalog, and identical exclusions for every lane.
        for u,i,r,t in events:
            if start<=t<end and u in user_map and i in item_map and r>=4 and item_map[i] not in seen[u]:
                labels[u].add(item_map[i])
        evaluated=[u for u in users if labels[u]]
        if not evaluated:
            raise ValueError("No eligible held-out queries under the proposed split")
        feature=_canonical({"catalog":list(range(len(catalog))),"training":pairs,
                           "queries":[[user_map[u],sorted(seen[u])] for u in evaluated]})
        if len(feature)>MAX_BYTES:
            raise ValueError("Approved feature transport bound exceeded")
        return feature,tuple({str(i):1 for i in sorted(labels[u])} for u in evaluated)
    development,dlabels=fold(TRAIN_END,DEV_END)
    holdout,hlabels=fold(DEV_END,2**63)
    return FrozenPilot(development,holdout,dlabels,hlabels,archive_sha256,rows_sha256,_sha(_canonical(pairs)))

