import os

from PyQt6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QTreeWidget,
    QTreeWidgetItem,
    QInputDialog,
    QMessageBox,
    QDialog,
    QSizePolicy,
    QMenu,
)
from PyQt6.QtCore import pyqtSignal, Qt
from PyQt6.QtGui import QFont, QBrush, QColor, QAction
from astropipes.db import get_db_manager
from astropipes.workflows import archive
from astropipes.gui.library.widgets.context_menus import build_sidebar_target_menu, build_sidebar_date_menu
from astropipes.gui.common.launcher import launch_viewer
from astropipes.gui.library.dialogs.mpc_log import MPCLogDialog
from datetime import datetime
from astropipes.gui.common.jobs import JobThread
from astropipes.workflows.stacking import generate_filter_masters, generate_session_stacks
from astropipes.gui.common.console_window import ConsoleOutputWindow
from astropipes.config import settings
from astropipes.core.paths import is_session_stack_fits_file
from astropipes.gui.library.dialogs.follow_up_filter import FollowUpFilterDialog

class LeftPanel(QWidget):
    menu_selection_changed = pyqtSignal(str, str)  # (category, value)
    target_renamed = pyqtSignal(str, str)  # (old_name, new_name)
    region_deleted = pyqtSignal(int)  # region id removed from database
    region_renamed = pyqtSignal(int, str)  # region id, new name

    def __init__(self, parent=None):
        super().__init__(parent)
        # region_id -> stack count in field (filled after user opens a region; session-only)
        self._region_stack_counts: dict[int, int] = {}
        # category name -> QLabel showing "<b>Name</b> (count)"
        self._category_labels: dict[str, QLabel] = {}
        layout = QVBoxLayout(self)
        self.menu_tree = QTreeWidget()
        self.menu_tree.setHeaderHidden(True)
        self.menu_tree.setIndentation(12)
        self.menu_tree.setAnimated(True)
        self.menu_tree.setMinimumWidth(200)
        self.menu_tree.setSelectionMode(QTreeWidget.SelectionMode.SingleSelection)
        self.menu_tree.setColumnCount(1)

        # Set up context menu for targets
        self.menu_tree.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.menu_tree.customContextMenuRequested.connect(self._show_context_menu)

        # Tight left padding so item labels (and setItemWidget rows) align with the branch area
        self.menu_tree.setStyleSheet("""
            QTreeWidget {
                color: #ffffff;
                font-size: 14px;
            }
            QTreeWidget::item {
                padding-top: 2px;
                padding-bottom: 2px;
                padding-right: 4px;
                padding-left: 2px;
            }
        """)

        # Initialize database connection
        db = get_db_manager()
        
        # Top-level items
        self.obslog_item = QTreeWidgetItem(["Obs log"])
        self.targets_item = QTreeWidgetItem(["Targets"])
        self.followup_item = QTreeWidgetItem(["Stacks"])
        self.dates_item = QTreeWidgetItem(["Dates"])
        self.regions_item = QTreeWidgetItem(["Regions"])
        self.menu_tree.addTopLevelItem(self.obslog_item)
        self.menu_tree.addTopLevelItem(self.targets_item)
        self.menu_tree.addTopLevelItem(self.dates_item)
        self.menu_tree.addTopLevelItem(self.followup_item)
        self.menu_tree.addTopLevelItem(self.regions_item)

        # Set bold font for expandable items
        bold_font = QFont()
        bold_font.setBold(True)
        self.targets_item.setFont(0, bold_font)
        self.obslog_item.setFont(0, bold_font)
        self.followup_item.setFont(0, bold_font)
        self.dates_item.setFont(0, bold_font)
        self.regions_item.setFont(0, bold_font)
        
        # Create darker brush for child items (used before calibration section)
        self.darker_brush = QBrush(QColor("#bbbbbb"))
        
        # Add children to Obs log (Runs and MPC Log)
        self.runs_item = QTreeWidgetItem(["Runs"])
        self.runs_item.setForeground(0, self.darker_brush)
        self.mpc_log_item = QTreeWidgetItem(["MPC Log"])
        self.mpc_log_item.setForeground(0, self.darker_brush)
        self.obslog_item.addChild(self.runs_item)
        self.obslog_item.addChild(self.mpc_log_item)
        
        # Calibration section
        self.calibration_item = QTreeWidgetItem(["Calibration"])
        self.calibration_item.setFont(0, bold_font)
        bias_count = db.get_calibration_file_count("Bias")
        darks_count = db.get_calibration_file_count("Dark")
        flats_count = db.get_calibration_file_count("Flat")
        self.bias_item = QTreeWidgetItem([f"Bias ({bias_count})"])
        self.bias_item.setForeground(0, self.darker_brush)
        self.darks_item = QTreeWidgetItem([f"Darks ({darks_count})"])
        self.darks_item.setForeground(0, self.darker_brush)
        self.flats_item = QTreeWidgetItem([f"Flats ({flats_count})"])
        self.flats_item.setForeground(0, self.darker_brush)
        self.calibration_item.addChild(self.bias_item)
        self.calibration_item.addChild(self.darks_item)
        self.calibration_item.addChild(self.flats_item)
        self.menu_tree.addTopLevelItem(self.calibration_item)

        # Populate targets (alphabetical) and dates immediately
        for target in sorted(db.get_unique_targets(), key=str.lower):
            count = len(
                [
                    f
                    for f in db.get_files_by_target(target)
                    if not is_session_stack_fits_file(f)
                ]
            )
            item = QTreeWidgetItem(self.targets_item)
            self._set_target_item_display(
                item, target, count, db.follow_up_is_flagged(target)
            )
        self._repopulate_follow_up_children()
        if settings.TIME_DISPLAY_MODE == 'Local':
            for date in reversed(db.get_unique_local_dates()):
                count = db.get_file_count_by_local_date(date)
                item = QTreeWidgetItem(self.dates_item, [f"{date} ({count})"])
                item.setForeground(0, self.darker_brush)
        else:
            for date in reversed(db.get_unique_dates()):
                count = db.get_file_count_by_date(date)
                item = QTreeWidgetItem(self.dates_item, [f"{date} ({count})"])
                item.setForeground(0, self.darker_brush)

        self._repopulate_regions_children()

        # Only Obs log expanded by default; other categories stay collapsed
        self.menu_tree.expandItem(self.obslog_item)

        layout.addWidget(self.menu_tree)
        self.setMinimumWidth(200)

        self.menu_tree.currentItemChanged.connect(self._emit_selection)

    def _update_category_counts(self):
        """Show the number of children next to each list category, e.g. "Regions (128)"."""
        for item, name in (
            (self.targets_item, "Targets"),
            (self.dates_item, "Dates"),
            (self.followup_item, "Stacks"),
            (self.regions_item, "Regions"),
        ):
            label = self._category_labels.get(name)
            if label is None:
                # Item text can only have one font, so a label widget draws the
                # bold title with the count in regular weight.
                row = QWidget()
                row.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
                lay = QHBoxLayout(row)
                lay.setContentsMargins(3, 1, 0, 1)
                label = QLabel()
                label.setTextFormat(Qt.TextFormat.RichText)
                label.setStyleSheet("color: #ffffff; font-size: 14px;")
                lay.addWidget(label, 0, Qt.AlignmentFlag.AlignVCenter)
                item.setText(0, "")
                self.menu_tree.setItemWidget(item, 0, row)
                self._category_labels[name] = label
            label.setText(
                f'<b>{name}</b> <span style="color: #999999;">({item.childCount()})</span>'
            )

    def _region_item_label(self, region_name: str, region_id: int) -> str:
        count = self._region_stack_counts.get(region_id)
        if count is None:
            return region_name
        return f"{region_name} ({count})"

    def set_region_stack_count(self, region_id: int, count: int, region_name: str):
        """Cache stack-in-field count and refresh the sidebar row label."""
        self._region_stack_counts[region_id] = count
        for i in range(self.regions_item.childCount()):
            child = self.regions_item.child(i)
            if child.data(0, Qt.ItemDataRole.UserRole) == region_id:
                child.setText(0, self._region_item_label(region_name, region_id))
                break

    def _follow_up_badge_widget(self, label_text: str) -> QWidget:
        """Small blue ``F`` to the left of ``Target (#)``. Narrow width + small inset so the row matches plain target items."""
        row = QWidget()
        row.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        lay = QHBoxLayout(row)
        lay.setContentsMargins(2, 1, 0, 1)
        lay.setSpacing(3)
        badge = QLabel("F")
        badge.setObjectName("followUpBadge")
        badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        badge.setFixedHeight(13)
        badge.setMinimumWidth(14)
        badge.setMaximumWidth(14)
        badge.setStyleSheet(
            """
            QLabel#followUpBadge {
                background-color: #2563eb;
                color: #ffffff;
                border-radius: 2px;
                font-size: 8px;
                font-weight: bold;
                padding: 0px 2px;
            }
            """
        )
        text = QLabel(label_text)
        text.setIndent(0)
        text.setStyleSheet("color: #bbbbbb; font-size: 14px;")
        text.setWordWrap(False)
        lay.addWidget(badge, 0, Qt.AlignmentFlag.AlignVCenter)
        lay.addWidget(text, 0, Qt.AlignmentFlag.AlignVCenter)
        return row

    def _set_target_item_display(
        self, item: QTreeWidgetItem, target_name: str, count: int, flagged: bool
    ) -> None:
        """Plain text or badge row for a target under Targets."""
        if flagged:
            item.setText(0, "")
            self.menu_tree.setItemWidget(
                item, 0, self._follow_up_badge_widget(f"{target_name} ({count})")
            )
        else:
            self.menu_tree.removeItemWidget(item, 0)
            item.setText(0, f"{target_name} ({count})")
        item.setData(0, Qt.ItemDataRole.UserRole, target_name)
        item.setForeground(0, self.darker_brush)

    def _repopulate_follow_up_children(self):
        """Refresh Follow-up subtree from the database (most recent image first)."""
        self.followup_item.takeChildren()
        db = get_db_manager()
        rows = []
        for target in db.follow_up_get_targets():
            files = db.get_files_by_target(target)
            n = sum(1 for f in files if is_session_stack_fits_file(f))
            latest = max((f.date_obs for f in files if f.date_obs), default=None)
            rows.append((target, n, latest))
        rows.sort(key=lambda r: r[0].lower())  # alphabetical tie-break
        rows.sort(key=lambda r: r[2] or datetime.min, reverse=True)
        for target, n, _ in rows:
            item = QTreeWidgetItem(self.followup_item, [f"{target} ({n})"])
            item.setData(0, Qt.ItemDataRole.UserRole, target)
            item.setForeground(0, self.darker_brush)
        self._update_category_counts()

    def _repopulate_regions_children(self):
        """Refresh Regions subtree from the database."""
        self.regions_item.takeChildren()
        db = get_db_manager()
        for region in sorted(db.get_all_regions(), key=lambda r: r.name.lower()):
            label = self._region_item_label(region.name, region.id)
            item = QTreeWidgetItem(self.regions_item, [label])
            item.setData(0, Qt.ItemDataRole.UserRole, region.id)
            item.setForeground(0, self.darker_brush)
        self._update_category_counts()

    def _emit_selection(self, current, previous):
        if current is self.obslog_item:
            # Don't emit for parent item, just expand/collapse
            return
        elif current is self.runs_item:
            self.menu_selection_changed.emit("runs", "")
        elif current is self.mpc_log_item:
            self.menu_selection_changed.emit("mpc_log", "")
        elif current is self.targets_item:
            self.menu_selection_changed.emit("targets", "")
        elif current is self.followup_item:
            self.menu_selection_changed.emit("followup", "")
        elif current is self.dates_item:
            self.menu_selection_changed.emit("dates", "")
        elif current.parent() is self.targets_item:
            target_name = current.data(0, Qt.ItemDataRole.UserRole)
            if not target_name:
                target_text = current.text(0)
                target_name = target_text.split(" (")[0]
            self.menu_selection_changed.emit("target", target_name)
        elif current.parent() is self.followup_item:
            target_name = current.data(0, Qt.ItemDataRole.UserRole)
            if not target_name:
                target_name = current.text(0).split(" (")[0]
            self.menu_selection_changed.emit("followup_target", target_name)
        elif current.parent() is self.dates_item:
            # Extract date from "Date (count)" format
            date_text = current.text(0)
            date_name = date_text.split(" (")[0]
            self.menu_selection_changed.emit("date", date_name)
        elif current.parent() is self.regions_item:
            region_id = current.data(0, Qt.ItemDataRole.UserRole)
            if region_id is not None:
                self.menu_selection_changed.emit("region", str(region_id))
        elif current is self.regions_item:
            self.menu_selection_changed.emit("regions", "")
        elif current is self.darks_item:
            self.menu_selection_changed.emit("darks", "")
        elif current is self.bias_item:
            self.menu_selection_changed.emit("bias", "")
        elif current is self.flats_item:
            self.menu_selection_changed.emit("flats", "")
        else:
            self.menu_selection_changed.emit("unknown", current.text(0))

    def _show_context_menu(self, pos):
        item = self.menu_tree.itemAt(pos)
        if item and item.parent() is self.targets_item:
            # This is a target item
            target_name = item.data(0, Qt.ItemDataRole.UserRole)
            if not target_name:
                target_name = item.text(0).split(" (")[0]
            db_ctx = get_db_manager()
            flagged = db_ctx.follow_up_is_flagged(target_name)

            def flag_follow_up():
                dbf = get_db_manager()
                files = dbf.get_files_by_target(target_name)
                raw = [f for f in files if not is_session_stack_fits_file(f)]
                filters = sorted({(f.filter_name or "Unknown") for f in raw})
                if not filters:
                    QMessageBox.warning(
                        self,
                        "No filters",
                        f"No light frames found for target '{target_name}' (excluding session stacks).",
                    )
                    return
                dlg = FollowUpFilterDialog(self, target_name, list(filters))
                if dlg.exec() != QDialog.DialogCode.Accepted:
                    return
                selected = dlg.selected_filters()
                if not selected:
                    QMessageBox.warning(self, "No selection", "Select at least one filter.")
                    return
                dbf.follow_up_set_filters(target_name, selected)
                self._repopulate_follow_up_children()
                self.refresh_counts()

            def remove_follow_up():
                get_db_manager().follow_up_clear(target_name)
                self._repopulate_follow_up_children()
                self.refresh_counts()

            def show_info():
                # Placeholder: show info for the target
                print(f"Show info for target: {target_name}")
            def rename_target():
                new_name, ok = QInputDialog.getText(self, "Rename Target", f"Enter new name for target '{target_name}':")
                if ok and new_name and new_name.strip() and new_name.strip() != target_name:
                    result = archive.rename_target(target_name, new_name.strip())
                    msg = f"Updated {result['files_updated']} files."
                    
                    # Add folder renaming information
                    if result['folder_renamed']:
                        msg += f"\n\nFolder renamed successfully from '{target_name}' to '{new_name.strip()}'"
                    elif result['folder_error']:
                        msg += f"\n\nFolder rename failed: {result['folder_error']}"
                    
                    if result['errors']:
                        msg += f"\n\nFile update errors:\n" + '\n'.join(f"{e['path']}: {e['error']}" for e in result['errors'])
                    
                    QMessageBox.information(self, "Rename Target", msg)
                    self.refresh_counts()
                    self.target_renamed.emit(target_name, new_name.strip())
            def generate_masters():
                """Generate masters for the target: calibrate, align, integrate all images per filter."""
                try:
                    db = get_db_manager()
                    files = db.get_files_by_target(target_name)
                    
                    if not files:
                        QMessageBox.warning(self, "No Files", f"No files found for target '{target_name}'.")
                        return
                    
                    # Show console window
                    console_window = ConsoleOutputWindow(f"Generating Masters: {target_name}", self)
                    console_window.show_and_raise()
                    
                    # Ensure threads are kept alive
                    if not hasattr(self, '_masters_generation_threads'):
                        self._masters_generation_threads = []
                    
                    # Create masters generation thread
                    thread = JobThread(
                        lambda log, cancel: generate_filter_masters(target_name, files, log, cancel),
                        capture_stdout=True,
                    )
                    self._masters_generation_threads.append(thread)
                    
                    def on_output(text):
                        console_window.append_text(text)
                    
                    def on_finished(result):
                        # Remove thread from list
                        if thread in self._masters_generation_threads:
                            self._masters_generation_threads.remove(thread)
                        
                        if result.get('error'):
                            console_window.append_text(f"\n{result['error']}\n")
                            return
                        
                        if result.get('success'):
                            console_window.append_text(f"\n✓ Masters generation completed successfully!\n")
                            console_window.append_text(f"Processed {result.get('total_filters', 0)} filter(s)\n")
                            console_window.append_text(f"Successful: {result.get('successful_filters', 0)}\n")
                            console_window.append_text(f"Failed: {result.get('failed_filters', 0)}\n")
                            
                            # Show summary dialog
                            summary = f"Masters generation completed for target '{target_name}'.\n\n"
                            summary += f"Filters processed: {result.get('total_filters', 0)}\n"
                            summary += f"Successful: {result.get('successful_filters', 0)}\n"
                            summary += f"Failed: {result.get('failed_filters', 0)}\n\n"
                            
                            if result.get('results'):
                                summary += "Results:\n"
                                for filter_name, filter_result in result['results'].items():
                                    if filter_result.get('success'):
                                        summary += f"  {filter_name}: ✓ Integrated image saved\n"
                                    else:
                                        summary += f"  {filter_name}: ✗ {filter_result.get('error', 'Unknown error')}\n"
                            
                            QMessageBox.information(self, "Masters Generation Complete", summary)
                        else:
                            console_window.append_text(f"\n✗ Masters generation failed\n")
                    
                    # Connect signals
                    thread.output.connect(on_output)
                    thread.finished.connect(on_finished)
                    console_window.cancel_requested.connect(thread.stop)
                    
                    # Start generation
                    console_window.append_text(f"Starting masters generation for target: {target_name}\n")
                    console_window.append_text(f"Total files: {len(files)}\n\n")
                    thread.start()
                    
                except Exception as e:
                    QMessageBox.critical(
                        self, 
                        "Masters Generation Error", 
                        f"An error occurred while starting masters generation:\n{str(e)}"
                    )
            
            def move_to_archive():
                # Confirm the action
                reply = QMessageBox.question(
                    self, 
                    "Move to Archive", 
                    f"Are you sure you want to move all files for target '{target_name}' to the archive?\n\n"
                    f"This will move the files to {settings.ARCHIVE_PATH} and remove them from the database.\n"
                    f"This action cannot be undone.",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No
                )
                
                if reply == QMessageBox.StandardButton.Yes:
                    try:
                        result = archive.archive_target(target_name, settings.ARCHIVE_PATH)
                        
                        if result['errors']:
                            error_msg = f"Archived {result['files_moved']} files and removed {result['files_removed']} database entries.\n\n"
                            error_msg += "Errors occurred:\n" + '\n'.join(f"{e['path']}: {e['error']}" for e in result['errors'])
                            QMessageBox.warning(self, "Archive Complete with Errors", error_msg)
                        else:
                            QMessageBox.information(
                                self, 
                                "Archive Complete", 
                                f"Successfully archived {result['files_moved']} files and removed {result['files_removed']} database entries."
                            )
                        
                        # Refresh the sidebar to reflect the changes
                        self.repopulate_targets_and_dates()
                        
                    except Exception as e:
                        QMessageBox.critical(
                            self, 
                            "Archive Error", 
                            f"An error occurred while archiving the target:\n{str(e)}"
                        )
            
            def add_to_mpc_log():
                """Add all files for this target to MPC log."""
                db = get_db_manager()
                files = db.get_files_by_target(target_name)
                
                if not files:
                    QMessageBox.warning(self, "No Files", f"No files found for target '{target_name}'.")
                    return
                
                # Open MPC log dialog
                dialog = MPCLogDialog(self, target_name=target_name)
                if dialog.exec() == QDialog.DialogCode.Accepted:
                    # Validate input
                    valid, error_msg = dialog.validate()
                    if not valid:
                        QMessageBox.warning(self, "Invalid Input", error_msg)
                        return
                    
                    # Get values from dialog
                    motion = dialog.get_motion()
                    magnitude = dialog.get_magnitude()
                    status = dialog.get_status()
                    
                    # Get observation date (start of observation - oldest file)
                    dates = [f.date_obs for f in files if f.date_obs]
                    if not dates:
                        QMessageBox.warning(self, "Error", "Could not determine observation date.")
                        return
                    observation_date = min(dates)
                    
                    # Get coordinates from first image (oldest)
                    first_file = min(files, key=lambda f: f.date_obs if f.date_obs else datetime.max)
                    ra_center = first_file.ra_center
                    dec_center = first_file.dec_center
                    
                    # Get number of images
                    num_images = len(files)
                    
                    # Get single exposure (use first file's exposure)
                    single_exposure = first_file.exptime if first_file.exptime else None
                    
                    # Calculate total exposure
                    exposures = [f.exptime for f in files if f.exptime]
                    total_exposure = sum(exposures) if exposures else None
                    
                    # No comment for target-level entries (or we could use empty string)
                    comment = None
                    
                    # Prepare MPC log data
                    mpc_data = {
                        'observation_date': observation_date,
                        'target_name': target_name,
                        'ra_center': ra_center,
                        'dec_center': dec_center,
                        'num_images': num_images,
                        'single_exposure': single_exposure,
                        'total_exposure': total_exposure,
                        'magnitude': magnitude,
                        'motion': motion,
                        'status': status,
                        'comment': comment
                    }
                    
                    try:
                        db_manager = get_db_manager()
                        db_manager.add_mpc_log_entry(mpc_data)
                        QMessageBox.information(self, "Success", "Observation added to MPC log successfully.")
                    except Exception as e:
                        QMessageBox.critical(self, "Error", f"Failed to add observation to MPC log:\n{str(e)}")
            
            def load_all_files_in_viewer():
                """Load all files for this target in FITS Viewer."""
                db = get_db_manager()
                files = db.get_files_by_target(target_name)
                
                if not files:
                    QMessageBox.warning(self, "No Files", f"No files found for target '{target_name}'.")
                    return
                
                # Sort files by date_obs (oldest first)
                sorted_files = sorted(files, key=lambda f: f.date_obs if f.date_obs else datetime.min)
                
                # Get file paths in chronological order
                file_paths = [f.path for f in sorted_files if f.path]
                
                if not file_paths:
                    QMessageBox.warning(self, "No Files", f"No valid file paths found for target '{target_name}'.")
                    return
                
                # Launch viewer with all files in chronological order
                launch_viewer(file_paths)
            
            def generate_daily_stacks():
                """Generate daily stacks for the target: group by session, calibrate, align, integrate."""
                try:
                    db = get_db_manager()
                    files = db.get_files_by_target(target_name)
                    
                    if not files:
                        QMessageBox.warning(self, "No Files", f"No files found for target '{target_name}'.")
                        return
                    
                    # Get unique filters from files
                    filters = set()
                    for file in files:
                        filter_name = file.filter_name
                        if filter_name:
                            filters.add(filter_name)
                        else:
                            filters.add("Unknown")
                    
                    filters = sorted(list(filters))
                    
                    # If multiple filters, prompt user to select one
                    selected_filter = None
                    if len(filters) > 1:
                        filter_name, ok = QInputDialog.getItem(
                            self,
                            "Select Filter",
                            f"Multiple filters found for target '{target_name}'. Select filter to use:",
                            filters,
                            0,  # Default to first filter
                            False  # Not editable
                        )
                        if not ok:
                            return  # User cancelled
                        selected_filter = filter_name
                    elif len(filters) == 1:
                        selected_filter = filters[0]
                    else:
                        QMessageBox.warning(self, "No Filters", f"No filter information found in files for target '{target_name}'.")
                        return
                    
                    # Filter files to only include those from the selected filter
                    if selected_filter == "Unknown":
                        filtered_files = [f for f in files if not f.filter_name]
                    else:
                        filtered_files = [f for f in files if f.filter_name == selected_filter]
                    
                    if not filtered_files:
                        QMessageBox.warning(self, "No Files", f"No files found for target '{target_name}' with filter '{selected_filter}'.")
                        return
                    
                    # Show console window
                    console_window = ConsoleOutputWindow(f"Generating Daily Stacks: {target_name} ({selected_filter})", self)
                    console_window.show_and_raise()
                    
                    # Ensure threads are kept alive
                    if not hasattr(self, '_daily_stacks_threads'):
                        self._daily_stacks_threads = []
                    
                    # Create daily stacks generation thread with filtered files
                    thread = JobThread(
                        lambda log, cancel: generate_session_stacks(
                            target_name, filtered_files, selected_filter, log, cancel)
                    )
                    self._daily_stacks_threads.append(thread)
                    
                    def on_output(text):
                        console_window.append_text(text)
                    
                    def on_finished(result):
                        # Remove thread from list
                        if thread in self._daily_stacks_threads:
                            self._daily_stacks_threads.remove(thread)
                        
                        if result.get('error'):
                            if result.get('single_session'):
                                # Special case: only one session - show info message instead of error
                                QMessageBox.information(
                                    self,
                                    "Single Session",
                                    f"Only one session found for target '{target_name}'.\n\n"
                                    "Daily stacks generation requires multiple sessions (images taken on different nights)."
                                )
                            else:
                                console_window.append_text(f"\n{result['error']}\n")
                            return
                        
                        if result.get('success'):
                            console_window.append_text(f"\n✓ Daily stacks generation completed successfully!\n")
                            console_window.append_text(f"Sessions processed: {result.get('sessions_processed', 0)}\n")
                            console_window.append_text(f"Stacks generated: {result.get('stacks_generated', 0)}\n")
                            
                            # Load all stacks in FITS Viewer
                            stack_paths = result.get('stack_paths', [])
                            if stack_paths:
                                console_window.append_text(f"\nLoading {len(stack_paths)} stack(s) in FITS Viewer...\n")
                                try:
                                    launch_viewer(stack_paths)
                                    console_window.append_text(f"✓ Stacks loaded in FITS Viewer\n")
                                except Exception as e:
                                    console_window.append_text(f"✗ Error loading stacks in viewer: {e}\n")
                        else:
                            console_window.append_text(f"\n✗ Daily stacks generation failed\n")
                    
                    # Connect signals
                    thread.output.connect(on_output)
                    thread.finished.connect(on_finished)
                    console_window.cancel_requested.connect(thread.stop)
                    
                    # Start generation
                    console_window.append_text(f"Starting daily stacks generation for target: {target_name}\n")
                    console_window.append_text(f"Total files: {len(files)}\n\n")
                    thread.start()
                    
                except Exception as e:
                    QMessageBox.critical(
                        self, 
                        "Daily Stacks Generation Error", 
                        f"An error occurred while starting daily stacks generation:\n{str(e)}"
                    )
            
            menu = build_sidebar_target_menu(
                self.menu_tree, 
                target_name=target_name, 
                show_info_callback=show_info, 
                rename_target_callback=rename_target,
                move_to_archive_callback=move_to_archive,
                generate_masters_callback=generate_masters,
                add_to_mpc_log_callback=add_to_mpc_log,
                load_in_viewer_callback=load_all_files_in_viewer,
                generate_daily_stacks_callback=generate_daily_stacks,
                flag_follow_up_callback=flag_follow_up if not flagged else None,
                remove_follow_up_callback=remove_follow_up if flagged else None,
            )
            menu.exec(self.menu_tree.viewport().mapToGlobal(pos))
        elif item and item.parent() is self.regions_item:
            region_id = item.data(0, Qt.ItemDataRole.UserRole)
            if region_id is None:
                return
            db = get_db_manager()
            region = db.get_region_by_id(region_id)
            if not region:
                return

            def rename_region():
                new_name, ok = QInputDialog.getText(
                    self,
                    "Rename region",
                    f"New name for region '{region.name}' (target {region.target}):",
                    text=region.name,
                )
                if not ok:
                    return
                new_name = new_name.strip()
                if not new_name or new_name == region.name:
                    return
                try:
                    archive.rename_region(region_id, new_name)
                except ValueError as e:
                    QMessageBox.warning(self, "Rename region", str(e))
                    return
                count = self._region_stack_counts.get(region_id)
                self._repopulate_regions_children()
                if count is not None:
                    self.set_region_stack_count(region_id, count, new_name)
                for i in range(self.regions_item.childCount()):
                    child = self.regions_item.child(i)
                    if child.data(0, Qt.ItemDataRole.UserRole) == region_id:
                        self.menu_tree.setCurrentItem(child)
                        break
                self.region_renamed.emit(region_id, new_name)

            def delete_region():
                reply = QMessageBox.question(
                    self,
                    "Delete region",
                    f"Delete region '{region.name}' for target '{region.target}'?\n\n"
                    "This removes the region from the database and deletes "
                    "associated PNG views on disk.",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No,
                )
                if reply != QMessageBox.StandardButton.Yes:
                    return
                views = db.get_region_views(region_id)
                for view in views:
                    png = view.png_path
                    if png and os.path.isfile(png):
                        try:
                            os.remove(png)
                        except OSError:
                            pass
                if not db.delete_region(region_id):
                    QMessageBox.warning(self, "Delete region", "Region could not be deleted.")
                    return
                self._region_stack_counts.pop(region_id, None)
                self._repopulate_regions_children()
                self.region_deleted.emit(region_id)

            menu = QMenu(self.menu_tree)
            rename_action = QAction("Rename region…", menu)
            rename_action.triggered.connect(rename_region)
            menu.addAction(rename_action)
            delete_action = QAction("Delete region…", menu)
            delete_action.triggered.connect(delete_region)
            menu.addAction(delete_action)
            menu.exec(self.menu_tree.viewport().mapToGlobal(pos))
        elif item and item.parent() is self.dates_item:
            # This is a date item
            date_text = item.text(0)
            date_name = date_text.split(" (")[0]
            
            def load_all_files_in_viewer():
                """Load all files for this date in FITS Viewer."""
                db = get_db_manager()
                if settings.TIME_DISPLAY_MODE == 'Local':
                    files = db.get_files_by_local_date(date_name)
                else:
                    files = db.get_files_by_date(date_name)
                
                if not files:
                    QMessageBox.warning(self, "No Files", f"No files found for date '{date_name}'.")
                    return
                
                # Sort files by date_obs (oldest first)
                sorted_files = sorted(files, key=lambda f: f.date_obs if f.date_obs else datetime.min)
                
                # Get file paths in chronological order
                file_paths = [f.path for f in sorted_files if f.path]
                
                if not file_paths:
                    QMessageBox.warning(self, "No Files", f"No valid file paths found for date '{date_name}'.")
                    return
                
                # Launch viewer with all files in chronological order
                launch_viewer(file_paths)
            
            menu = build_sidebar_date_menu(
                self.menu_tree,
                date_name=date_name,
                load_in_viewer_callback=load_all_files_in_viewer
            )
            menu.exec(self.menu_tree.viewport().mapToGlobal(pos))

    def set_menu_index(self, index):
        # For backward compatibility, map index 0 to runs_item
        if index == 0:
            self.menu_tree.setCurrentItem(self.runs_item)
        else:
            item = [self.obslog_item, self.targets_item, self.dates_item][index]
            self.menu_tree.setCurrentItem(item)

    def refresh_counts(self):
        """Refresh the file counts for all items in the tree."""
        db = get_db_manager()
        
        # Refresh target counts
        for i in range(self.targets_item.childCount()):
            child = self.targets_item.child(i)
            target_name = child.data(0, Qt.ItemDataRole.UserRole)
            if not target_name:
                target_name = child.text(0).split(" (")[0]
            count = len(
                [
                    f
                    for f in db.get_files_by_target(target_name)
                    if not is_session_stack_fits_file(f)
                ]
            )
            self._set_target_item_display(
                child, target_name, count, db.follow_up_is_flagged(target_name)
            )
        
        # Refresh date counts
        for i in range(self.dates_item.childCount()):
            child = self.dates_item.child(i)
            date_name = child.text(0).split(" (")[0]
            if settings.TIME_DISPLAY_MODE == 'Local':
                count = db.get_file_count_by_local_date(date_name)
            else:
                count = db.get_file_count_by_date(date_name)
            child.setText(0, f"{date_name} ({count})")
        
        # Refresh calibration counts
        bias_count = db.get_calibration_file_count("Bias")
        darks_count = db.get_calibration_file_count("Dark")
        flats_count = db.get_calibration_file_count("Flat")
        self.bias_item.setText(0, f"Bias ({bias_count})")
        self.darks_item.setText(0, f"Darks ({darks_count})")
        self.flats_item.setText(0, f"Flats ({flats_count})")
        self._repopulate_follow_up_children()

    def repopulate_targets_and_dates(self):
        """Clear and repopulate the targets and dates lists from the database."""
        db = get_db_manager()
        # Remove all children from targets and dates
        self.targets_item.takeChildren()
        self.dates_item.takeChildren()
        # Repopulate targets (alphabetical)
        for target in sorted(db.get_unique_targets(), key=str.lower):
            count = len(
                [
                    f
                    for f in db.get_files_by_target(target)
                    if not is_session_stack_fits_file(f)
                ]
            )
            item = QTreeWidgetItem(self.targets_item)
            self._set_target_item_display(
                item, target, count, db.follow_up_is_flagged(target)
            )
        self._repopulate_follow_up_children()
        self._repopulate_regions_children()
        # Repopulate dates
        if settings.TIME_DISPLAY_MODE == 'Local':
            for date in reversed(db.get_unique_local_dates()):
                count = db.get_file_count_by_local_date(date)
                item = QTreeWidgetItem(self.dates_item, [f"{date} ({count})"])
                item.setForeground(0, self.darker_brush)
        else:
            for date in reversed(db.get_unique_dates()):
                count = db.get_file_count_by_date(date)
                item = QTreeWidgetItem(self.dates_item, [f"{date} ({count})"])
                item.setForeground(0, self.darker_brush)
        self._update_category_counts()

    def repopulate_regions(self):
        """Refresh only the Regions sidebar section."""
        self._repopulate_regions_children()