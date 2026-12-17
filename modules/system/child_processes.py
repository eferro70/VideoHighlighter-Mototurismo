"""Keep the app's entry script out of its helper processes.

Spawned multiprocessing children normally re-import the parent's __main__
module. This wrapper prevents that import without modifying the parent
module's __file__ or __spec__ attributes.
"""
from types import ModuleType
from typing import Optional


def keep_main_out_of_children(main_module: Optional[ModuleType] = None) -> None:
    """Prevent spawned children from re-running the entry script.

    The main_module argument is retained for API compatibility.
    """
    import multiprocessing.spawn as spawn

    # The preparation data is generated in the parent. Removing these keys
    # prevents the child from importing __main__ by name or by file path.
    if getattr(spawn.get_preparation_data, "_vh_keep_main_out", False):
        return

    original = spawn.get_preparation_data

    def get_preparation_data_without_main(name):
        data = original(name)
        data.pop("init_main_from_path", None)
        data.pop("init_main_from_name", None)
        return data

    get_preparation_data_without_main._vh_keep_main_out = True
    spawn.get_preparation_data = get_preparation_data_without_main
