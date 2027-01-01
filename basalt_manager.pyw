"""Basalt Manager — thin entry-point launcher & backwards-compatible re-export shim."""
from __future__ import annotations

import sys

from basalt_manager.app import BasaltManagerApp, main
from basalt_manager.core import state
from basalt_manager.core.calibration import (
    _extract_metrics_speeds,
    _metrics_req_key,
    _parse_quick_test_sse,
    _profile_speed_fingerprint,
    _select_new_metrics_entry,
    estimate_profile_speed,
    load_speed_calibrations,
    save_speed_calibration,
)
from basalt_manager.core.catalog import (
    MODEL_CATALOG,
    PROFILE_LABELS,
    auto_create_model_profiles,
    find_catalog_entry,
    find_installed_model_path,
    friendly_profile_label,
    load_cached_model_catalog,
    sync_model_catalog_from_github,
    validate_basalt_config_dict,
)
from basalt_manager.core.hardware import (
    estimate_profile_memory,
    format_gpu_banner,
    probe_hardware_memory,
    probe_live_hardware_stats,
    probe_system_ram_gib,
)
from basalt_manager.core.state import (
    APP_NAME,
    APP_VERSION,
    DEFAULT_MANAGER_SETTINGS,
    EXE_DIR,
    _parse_semver,
    disk_free_info,
    find_latest_engine_log,
    get_engram_dir,
    get_lan_ip,
    get_local_basalt_version,
    get_weights_dir,
    load_manager_settings,
    read_or_create_key,
    save_key,
    save_manager_settings,
    set_app_dir,
)
from basalt_manager.core.storage import (
    _is_secondary_part_name,
    create_ntfs_symlink,
    inspect_basalt_pack,
    move_file_with_progress,
    preview_split_plan,
)
from basalt_manager.core.updater import (
    build_self_update_cmd,
    fetch_manager_latest_release,
    is_trusted_release_url,
    parse_sha256sums,
    parse_uv_lock_requirements,
    verify_file_sha256,
)
from basalt_manager.ui.theme import (
    apply_window_icon,
    bind_mousewheel,
    make_btn,
    refresh_dynamic_gpu_options,
)
from basalt_manager.ui.tray import Win32TrayIcon

if sys.platform == "win32":
    from basalt_manager.ui.tray import _NOTIFYICONDATAW

_DYNAMIC_STATE_ATTRS = frozenset({
    "APP_DIR",
    "MODELS_DIR",
    "SETTINGS_FILE",
    "BASALT_EXE",
    "VENV_PYTHON",
    "VENV_PIP",
    "VENV_HF",
    "API_KEY_FILE",
    "MODEL_CATALOG_CACHE_FILE",
    "SPEED_CALIBRATION_FILE",
})


def __getattr__(name: str):
    if name in _DYNAMIC_STATE_ATTRS:
        return getattr(state, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


if __name__ == "__main__":
    main()
