"""Bounded CPU-only two-tower reference and comparable train-only baselines.

One user embedding and one item embedding are learned by pairwise ranking.
The CLI's public packet contains training pairs and label-free queries only.
"""
from math import exp
from random import Random
import json
import sys
from collections import Counter, defaultdict

MAX_PAIRS = 240
MAX_USERS = 24
MAX_ITEMS = 96
MAX_QUERIES = 16


def load_public(packet):
    if not isinstance(packet, dict) or set(packet) != {"catalog", "training", "queries"}:
        raise ValueError("Expected label-free features only")
    catalog, training, queries = (packet[key] for key in ("catalog","training","queries"))
    if (not isinstance(catalog,list) or not 1 <= len(catalog) <= MAX_ITEMS
            or any(type(i) is not int or not 0 <= i < MAX_ITEMS for i in catalog)
            or len(set(catalog)) != len(catalog)):
        raise ValueError("Invalid bounded catalog")
    items=set(catalog)
    if (not isinstance(training,list) or not 1 <= len(training) <= MAX_PAIRS
            or any(not isinstance(e,list) or len(e)!=2 or type(e[0]) is not int
                   or not 0 <= e[0] < MAX_USERS or type(e[1]) is not int or e[1] not in items for e in training)):
        raise ValueError("Invalid training pairs")
    pairs = [tuple(row) for row in training]
    if len(set(pairs)) != len(pairs):
        raise ValueError("Duplicate training pairs")
    if not isinstance(queries,list) or not 1 <= len(queries) <= MAX_QUERIES:
        raise ValueError("Invalid query count")
    user_ids=set()
    for query in queries:
        if not isinstance(query,list) or len(query)!=2:
            raise ValueError("Invalid query")
        uid, seen=query
        if (type(uid) is not int or not 0 <= uid < MAX_USERS or uid in user_ids or not isinstance(seen,list)
            or any(type(i) is not int or i not in items for i in seen) or len(seen)!=len(set(seen))):
            raise ValueError("Invalid held-out query features")
        user_ids.add(uid)
    return tuple(sorted(catalog)), pairs, queries


def train_towers(catalog, pairs, *, seed=71, dim=8, epochs=5, rate=0.08):
    if type(dim) is not int or not 1<=dim<=16 or type(epochs) is not int or not 1<=epochs<=10:
        raise ValueError("Training budget exceeds the pilot")
    if not 0 < rate <= .2:
        raise ValueError("Learning rate outside the pilot")
    rng=Random(seed)
    positives=defaultdict(set)
    for u,i in pairs:
        positives[u].add(i)
    def vec():
        return [rng.uniform(-.1,.1) for _ in range(dim)]
    user={u:vec() for u in sorted(positives)}
    # No cold-item embedding is invented from validation or holdout data.
    item={i:vec() for i in sorted({i for _,i in pairs})}
    negatives={u:sorted(set(item)-liked) for u,liked in positives.items()}
    order=sorted(pairs)
    for _ in range(epochs):
        rng.shuffle(order)
        for u,p in order:
            if not negatives[u]:
                continue
            n=rng.choice(negatives[u]); a,b,c=user[u],item[p],item[n]
            d=sum(x*(y-z) for x,y,z in zip(a,b,c))
            err=rate/(1+exp(max(-40,min(40,d))))
            for k in range(dim):
                x,y,z=a[k],b[k],c[k]
                a[k]+=err*(y-z)-rate*.002*x
                b[k]+=err*x-rate*.002*y
                c[k]-=err*x+rate*.002*z
    return user,item


def rankings(packet, *, mode="two-tower", cutoff=50):
    if type(cutoff) is not int or not 1<=cutoff<=50:
        raise ValueError("Invalid cutoff")
    catalog,pairs,queries=load_public(packet)
    pop=Counter(i for _,i in pairs)
    histories=defaultdict(set)
    for u,i in pairs:
        histories[u].add(i)
    similarity=Counter((i,j) for looked in histories.values() for i in looked for j in looked if i!=j)
    if mode=="two-tower":
        user,item=train_towers(catalog,pairs)
    elif mode not in {"popularity","item-item"}:
        raise ValueError("Unknown ranking lane")
    result=[]
    for u,seen in queries:
        eligible=set(catalog)-set(seen)
        def score(i):
            if mode=="item-item":
                return sum(similarity[h,i] for h in histories[u])
            if mode=="two-tower" and u in user and i in item:
                return sum(a*b for a,b in zip(user[u],item[i]))
            return 0
        ranked=sorted(eligible,key=lambda i:(-score(i),-pop[i],i))[:cutoff]
        result.append([str(i) for i in ranked])
    return result


if __name__=="__main__":
    print(json.dumps(rankings(json.load(sys.stdin)),separators=(",",":")))

