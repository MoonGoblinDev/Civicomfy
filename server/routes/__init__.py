# ================================================
# File: server/routes/__init__.py
# ================================================
# Importing each module registers its routes on ComfyUI's PromptServer.
import importlib
import logging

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

_log = logging.getLogger("civicomfy")

# Newer features: a broken or missing module must not take the whole extension down.
for _name in ("DownloadFiles", "Companions", "HuggingFace", "Workflows"):
    try:
        importlib.import_module(f".{_name}", __name__)
    except Exception:
        _log.warning("[Civicomfy] Could not load routes from %s; that feature is unavailable.", _name,
                     exc_info=True)
