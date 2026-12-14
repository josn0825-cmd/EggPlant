"""egg_eval_tool: adapter-injected, resumable evaluation-check ranking skeleton.

Public interfaces live in :mod:`egg_eval_tool.adapters.base`. Real data access is
always provided by adapter classes registered through the job config
(``adapter_class: "package.module:ClassName"``); this package never imports them.
"""

__version__ = "0.1.0"
INTERFACE_VERSION = "1.0"
