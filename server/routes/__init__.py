# ================================================
# File: server/routes/__init__.py
# ================================================
# Importing each module registers its routes on ComfyUI's PromptServer.
from . import CancelDownload
from . import ClearHistory
from . import DownloadModel
from . import GetBaseModels
from . import GetModelDetails
from . import GetModelTypes
from . import GetModelDirs
from . import GetStatus
from . import OpenPath
from . import RetryDownload
from . import SearchModels
