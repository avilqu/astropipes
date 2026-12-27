from PyQt6.QtWidgets import QMenuBar
from PyQt6.QtGui import QAction

def create_menu_bar(
    parent,
    on_exit,
    on_scan,
    on_settings=None,
    on_refresh=None,
    on_cleanup=None,
    on_generate_session_stacks=None,
    on_generate_region_views=None,
    on_generate_region_diffs=None,
    console=None,
):
    """Create the menu bar with File, Database, Actions and View menus, and connect actions to callbacks.
    console: the shared ConsoleOutputWindow, shown/hidden from View → Console."""
    menubar = parent.menuBar() if hasattr(parent, 'menuBar') else QMenuBar(parent)

    # Create File menu
    file_menu = menubar.addMenu("File")
    if on_settings is not None:
        settings_action = QAction("Settings", parent)
        settings_action.setShortcut("Ctrl+,")
        settings_action.triggered.connect(on_settings)
        file_menu.addAction(settings_action)
    exit_action = QAction("Exit", parent)
    exit_action.setShortcut("Ctrl+Q")
    exit_action.triggered.connect(on_exit)
    file_menu.addAction(exit_action)

    # Create Database menu
    db_menu = menubar.addMenu("Database")
    scan_action = QAction("Scan for new files", parent)
    scan_action.triggered.connect(on_scan)
    db_menu.addAction(scan_action)
    if on_refresh is not None:
        refresh_action = QAction("Refresh database", parent)
        refresh_action.triggered.connect(on_refresh)
        db_menu.addAction(refresh_action)
    if on_cleanup is not None:
        cleanup_action = QAction("Cleanup temp directories", parent)
        cleanup_action.triggered.connect(on_cleanup)
        db_menu.addAction(cleanup_action)

    actions_menu = None
    if (
        on_generate_session_stacks is not None
        or on_generate_region_views is not None
        or on_generate_region_diffs is not None
    ):
        actions_menu = menubar.addMenu("Actions")
    if actions_menu is not None and on_generate_session_stacks is not None:
        gen_session = QAction("Generate session stacks", parent)
        gen_session.triggered.connect(on_generate_session_stacks)
        actions_menu.addAction(gen_session)
    if actions_menu is not None and on_generate_region_views is not None:
        region_views = QAction("Generate region views", parent)
        region_views.triggered.connect(lambda: on_generate_region_views())
        actions_menu.addAction(region_views)
    if actions_menu is not None and on_generate_region_diffs is not None:
        # on_generate_region_diffs(recent_only): REF / NEW / DIFF files in PROCESSED_PATH/regions/
        diffs_menu = actions_menu.addMenu("Generate diff files")
        all_regions = QAction("All regions", parent)
        all_regions.triggered.connect(lambda: on_generate_region_diffs(False))
        diffs_menu.addAction(all_regions)
        recent_regions = QAction("Recent regions", parent)
        recent_regions.triggered.connect(lambda: on_generate_region_diffs(True))
        diffs_menu.addAction(recent_regions)

    if console is not None:
        view_menu = menubar.addMenu("View")
        console_action = QAction("Console", parent)
        console_action.setCheckable(True)
        console_action.setChecked(console.isVisible())
        console_action.triggered.connect(
            lambda checked: console.show_and_raise() if checked else console.hide()
        )
        console.visibility_changed.connect(console_action.setChecked)
        view_menu.addAction(console_action)

    return menubar 