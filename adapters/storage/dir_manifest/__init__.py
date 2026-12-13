"""``dir_manifest``：目录 + 清单的 ``ProjectStore`` 实现（12 §1）。

入口：``DirManifestStore``。
"""

from .compounds import DirManifestCompoundRepository
from .environments import DirManifestEnvironmentRepository
from .experiment_records import (
    ExperimentRecordChannel,
    RECORD_CHANNEL_KEY_EXPERIMENTS,
)
from .exposure_baselines import ExposureRecordChannel, RECORD_CHANNEL_KEY
from .reagents import DirManifestReagentRepository
from .errors import (
    BoardIntegrityError,
    DuplicateEntity,
    NotFound,
    PathEscape,
    ProjectLocked,
    RunImmutable,
    SchemaMajorMismatch,
    StorageError,
)
from .store import DirManifestStore, init_project
from .trash import (
    TrashError,
    ensure_gitignore,
    experiment_attachments,
    list_entries,
    purge_entries,
    restore_entries,
    trash_experiment,
)

from core.design.environment import (
    DEFAULT_BASELINE_REPOSITORY_KEY,
    register_baseline_repository,
)
from core.design.entity import (
    DEFAULT_COMPOUND_REPOSITORY_KEY,
    DEFAULT_REAGENT_REPOSITORY_KEY,
    register_compound_repository,
    register_reagent_repository,
)
from core.design.record_channels import register_record_channel
from core.design.ports import (
    DEFAULT_PROJECT_INITIALIZER_KEY,
    DEFAULT_PROJECT_STORE_KEY,
    register_project_initializer,
    register_project_store,
)

#: 本包即默认实现（b-503 / b-505）：导入即注册，消费方经
#: ``core.design.ports.get_project_store`` / ``get_project_initializer`` 与
#: ``core.design.entity.get_compound_repository`` / ``get_reagent_repository`` 取用。
register_project_store(DEFAULT_PROJECT_STORE_KEY, DirManifestStore)
register_project_initializer(DEFAULT_PROJECT_INITIALIZER_KEY, init_project)
register_compound_repository(
    DEFAULT_COMPOUND_REPOSITORY_KEY, DirManifestCompoundRepository
)
register_reagent_repository(DEFAULT_REAGENT_REPOSITORY_KEY, DirManifestReagentRepository)
register_baseline_repository(
    DEFAULT_BASELINE_REPOSITORY_KEY, DirManifestEnvironmentRepository
)
register_record_channel(RECORD_CHANNEL_KEY, ExposureRecordChannel)
# b-557：实验记录走独立 key；不 replace exposure_baselines。
register_record_channel(RECORD_CHANNEL_KEY_EXPERIMENTS, ExperimentRecordChannel)

__all__ = [
    "DirManifestStore",
    "init_project",
    "DirManifestCompoundRepository",
    "DirManifestEnvironmentRepository",
    "DirManifestReagentRepository",
    "StorageError",
    "BoardIntegrityError",
    "DuplicateEntity",
    "PathEscape",
    "ProjectLocked",
    "SchemaMajorMismatch",
    "RunImmutable",
    "NotFound",
    "TrashError",
    "ensure_gitignore",
    "experiment_attachments",
    "trash_experiment",
    "restore_entries",
    "purge_entries",
    "list_entries",
]
