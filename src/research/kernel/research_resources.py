"""Pure bounded resource request for reviewed Python research; never an execution grant."""
from dataclasses import dataclass

MIB = 1024 * 1024
MAX_OBJECT_DATASET_BYTES = 16 * MIB


@dataclass(frozen=True, slots=True)
class ResearchResourceBudget:
    """Requested ceilings for the opt-in, independently approved object-backed profile.

    Construction grants no access or permission to run. Every requested value is
    mandatory, digest-pinned and must be enforced by an explicitly capable worker.
    Byte limits cover aggregate uncompressed bytes per channel and guest lane.
    Protected evaluation limits are evaluator-side and do not authorize data export.
    """

    vcpus: int
    memory_bytes: int
    overlay_bytes: int
    wall_seconds: int
    command_seconds: int
    cpu_seconds: int
    address_space_bytes: int
    open_files: int
    processes: int
    max_file_bytes: int
    max_dataset_bytes: int
    max_prediction_bytes: int
    max_artifact_bytes: int
    max_artifacts: int
    artifact_retention_seconds: int
    max_log_bytes: int
    max_evaluation_samples: int
    max_candidates_per_sample: int
    max_evaluation_bytes: int

    def __post_init__(self):
        ranges = {
            "vcpus": (1, 2), "memory_bytes": (MIB, 512 * MIB), "overlay_bytes": (MIB, 512 * MIB),
            "wall_seconds": (1, 180), "command_seconds": (1, 120), "cpu_seconds": (1, 60),
            "address_space_bytes": (1, 512 * MIB), "open_files": (1, 128), "processes": (1, 64),
            "max_file_bytes": (1, MAX_OBJECT_DATASET_BYTES),
            "max_dataset_bytes": (1, MAX_OBJECT_DATASET_BYTES), "max_prediction_bytes": (1, 512 * 1024),
            "max_artifact_bytes": (0, 4 * MIB), "max_artifacts": (0, 8),
            "artifact_retention_seconds": (0, 7 * 86_400), "max_log_bytes": (0, 64 * 1024),
            "max_evaluation_samples": (1, 1000), "max_candidates_per_sample": (1, 2000),
            "max_evaluation_bytes": (1, 8 * MIB),
        }
        if any(type(value := getattr(self, key)) is not int or not low <= value <= high
               for key, (low, high) in ranges.items()):
            raise ValueError("Research resource request exceeds the versioned native ceilings")
        artifacts_enabled = self.max_artifacts > 0
        if (self.memory_bytes % MIB or self.overlay_bytes % MIB
                or not self.cpu_seconds <= self.command_seconds <= self.wall_seconds
                or self.address_space_bytes > self.memory_bytes
                or self.max_file_bytes > self.overlay_bytes
                or self.max_prediction_bytes > self.max_file_bytes
                or self.max_artifact_bytes > self.max_artifacts * self.max_file_bytes
                or (self.max_artifact_bytes > 0) != artifacts_enabled
                or (self.artifact_retention_seconds > 0) != artifacts_enabled
                or self.max_dataset_bytes + self.max_prediction_bytes + self.max_artifact_bytes > self.overlay_bytes):
            raise ValueError("Research resource request has inconsistent channel, storage, or timeout limits")
