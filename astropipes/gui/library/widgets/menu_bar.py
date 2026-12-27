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
    on_regions_update=None,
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
        or on_regions_update is not None
    ):
        actions_menu = menubar.addMenu("Actions")
    if actions_menu is not None and on_generate_session_stacks is not None:
        gen_session = QAction("Generate session stacks", parent)
        gen_session.triggered.connect(on_generate_session_stacks)
        actions_menu.addAction(gen_session)
    if actions_menu is not None and on_regions_update is not None:
        # on_regions_update(recent_only): REF / NEW / DIFF exports into PROCESSED_PATH/regions/
        regions_menu = actions_menu.addMenu("Generate region views")
        all_targets = QAction("All targets", parent)
        all_targets.triggered.connect(lambda: on_regions_update(False))
        regions_menu.addAction(all_targets)
        recent_targets = QAction("Recent targets", parent)
        recent_targets.triggered.connect(lambda: on_regions_update(True))
        regions_menu.addAction(recent_targets)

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