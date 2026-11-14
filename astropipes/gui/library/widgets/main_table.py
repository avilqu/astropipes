#!/usr/bin/env python3
"""
Table widget for displaying FITS files in a flat, sortable table (no run grouping).
"""

import os
from PyQt6.QtWidgets import (
    QTableWidget, QTableWidgetItem, QHeaderView, QMessageBox
)
from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QColor
from astropipes.gui.library.widgets.context_menus import build_single_file_menu, build_multi_file_menu, build_empty_menu, calibrate_and_compare_file, delete_files_with_confirmation
from astropipes.gui.common.header_window import HeaderViewer
from astropipes.gui.common.console_window import ConsoleOutputWindow
from astropipes.fits.header import get_fits_header_as_json
from astropipes.gui.library.threads import PlatesolvingThread
from astropipes.core.timefmt import to_display_time
from astropipes.gui.common.launcher import launch_viewer
from astropipes.gui.common.jobs import JobThread
from astropipes.core.paths import is_session_stack_fits_file
from astropipes.workflows.regions import effective_reference_stacks, set_reference_stack
from astropipes.workflows.sessions import norm_path

FITS_TABLE_HEADERS = [
    "Filename",
    "Date obs",
    "Target",
    "Filter",
    "Count",
    "Exposure",
    "Bin",
    "Gain",
    "Offset",
    "CCD temp",
    "Focus",
    "Size",
    "Image Scale",
    "RA Center",
    "DEC Center",
    "WCS Type",
]
FITS_TABLE_COLUMN_WIDTHS = [260,140, 100, 50, 52, 80, 60, 60, 60, 80, 60, 80, 80, 100, 100, 80]
FITS_TABLE_COUNT_COLUMN = 4


def configure_fits_table_widget(table: QTableWidget, *, show_stack_count_column: bool = False):
    """Apply Follow-up / main table column layout to any QTableWidget."""
    table.setColumnCount(len(FITS_TABLE_HEADERS))
    table.setHorizontalHeaderLabels(FITS_TABLE_HEADERS)
    table.setColumnHidden(FITS_TABLE_COUNT_COLUMN, not show_stack_count_column)
    header = table.horizontalHeader()
    for i in range(len(FITS_TABLE_HEADERS)):
        header.setSectionResizeMode(i, QHeaderView.ResizeMode.Interactive)
    for i, width in enumerate(FITS_TABLE_COLUMN_WIDTHS):
        table.setColumnWidth(i, width)


def add_fits_file_to_table_row(table: QTableWidget, row: int, fits_file):
    """Populate one row with the same cells as MainFitsTableWidget (Follow-up view)."""
    filename = os.path.basename(fits_file.path)
    filename_item = QTableWidgetItem(filename)
    filename_item.setTextAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
    filename_item.setToolTip(fits_file.path)
    filename_item.setData(Qt.ItemDataRole.UserRole, fits_file.path)
    table.setItem(row, 0, filename_item)
    if fits_file.date_obs:
        dt_disp = to_display_time(fits_file.date_obs)
        date_str = dt_disp.strftime("%Y-%m-%d %H:%M:%S") if dt_disp else "-"
    else:
        date_str = "-"
    date_item = QTableWidgetItem(date_str)
    date_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
    table.setItem(row, 1, date_item)
    target_item = QTableWidgetItem(fits_file.target or "-")
    target_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
    table.setItem(row, 2, target_item)
    filter_name = fits_file.filter_name or "-"
    filter_item = QTableWidgetItem(filter_name)
    filter_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
    filter_name_upper = filter_name.upper()
    if filter_name_upper == "R":
        filter_item.setForeground(QColor(220, 30, 30))
    elif filter_name_upper == "G":
        filter_item.setForeground(QColor(30, 180, 30))
    elif filter_name_upper == "B":
        filter_item.setForeground(QColor(30, 80, 220))
    table.setItem(row, 3, filter_item)
    sc = getattr(fits_file, "stack_frame_count", None)
    count_item = QTableWidgetItem(str(sc) if sc is not None else "-")
    count_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
    table.setItem(row, 4, count_item)
    exposure_str = f"{fits_file.exptime:.1f}s" if fits_file.exptime else "-"
    exposure_item = QTableWidgetItem(exposure_str)
    exposure_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
    table.setItem(row, 5, exposure_item)
    binning_item = QTableWidgetItem(fits_file.binning or "-")
    binning_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
    table.setItem(row, 6, binning_item)
    gain_str = f"{fits_file.gain:.1f}" if fits_file.gain else "-"
    gain_item = QTableWidgetItem(gain_str)
    gain_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
    table.setItem(row, 7, gain_item)
    offset_str = f"{fits_file.offset:.1f}" if fits_file.offset else "-"
    offset_item = QTableWidgetItem(offset_str)
    offset_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
    table.setItem(row, 8, offset_item)
    temp_str = f"{fits_file.ccd_temp:.1f}°C" if fits_file.ccd_temp else "-"
    temp_item = QTableWidgetItem(temp_str)
    temp_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
    table.setItem(row, 9, temp_item)
    focus_item = QTableWidgetItem(
        str(int(fits_file.focus_position)) if fits_file.focus_position is not None else "-"
    )
    focus_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
    table.setItem(row, 10, focus_item)
    if fits_file.size_x and fits_file.size_y:
        size_str = f"{fits_file.size_x} × {fits_file.size_y}"
    else:
        size_str = "-"
    size_item = QTableWidgetItem(size_str)
    size_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
    table.setItem(row, 11, size_item)
    scale_str = f'{fits_file.image_scale:.2f}"' if fits_file.image_scale else "-"
    scale_item = QTableWidgetItem(scale_str)
    scale_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
    table.setItem(row, 12, scale_item)
    if fits_file.ra_center:
        ra_hours = fits_file.ra_center / 15.0
        ra_h = int(ra_hours)
        ra_m = int((ra_hours - ra_h) * 60)
        ra_s = (ra_hours - ra_h - ra_m / 60) * 3600
        ra_str = f"{ra_h:02d}:{ra_m:02d}:{ra_s:05.2f}"
    else:
        ra_str = "-"
    ra_item = QTableWidgetItem(ra_str)
    ra_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
    table.setItem(row, 13, ra_item)
    if fits_file.dec_center:
        dec_deg = fits_file.dec_center
        dec_sign = "+" if dec_deg >= 0 else "-"
        dec_deg_abs = abs(dec_deg)
        dec_d = int(dec_deg_abs)
        dec_m = int((dec_deg_abs - dec_d) * 60)
        dec_s = (dec_deg_abs - dec_d - dec_m / 60) * 3600
        dec_str = f"{dec_sign}{dec_d:02d}:{dec_m:02d}:{dec_s:04.1f}"
    else:
        dec_str = "-"
    dec_item = QTableWidgetItem(dec_str)
    dec_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
    table.setItem(row, 14, dec_item)
    wcs_item = QTableWidgetItem(fits_file.wcs_type or "-")
    wcs_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
    table.setItem(row, 15, wcs_item)


def apply_fits_table_striping(table: QTableWidget):
    """Zebra striping matching MainFitsTableWidget."""
    palette = table.palette()
    base_color = palette.color(table.backgroundRole())
    is_dark = base_color.value() < 128 if hasattr(base_color, "value") else False
    color1 = QColor(40, 40, 40) if is_dark else QColor(255, 255, 255)
    color2 = QColor(55, 55, 55) if is_dark else QColor(245, 245, 245)
    for row in range(table.rowCount()):
        color = color2 if row % 2 == 1 else color1
        for col in range(table.columnCount()):
            cell = table.item(row, col)
            if cell:
                cell.setBackground(color)
                if is_dark and cell.foreground().color() == QColor():
                    cell.setForeground(QColor(230, 230, 230))


class MainFitsTableWidget(QTableWidget):
    """Table widget for displaying FITS files in a flat, sortable table."""
    selection_changed = pyqtSignal(list)  # Emits list of selected fits_file_ids
    platesolving_completed = pyqtSignal()
    database_refresh_requested = pyqtSignal()  # New signal for database refresh

    COUNT_COLUMN = FITS_TABLE_COUNT_COLUMN

    def __init__(self, parent=None):
        super().__init__(parent)
        self.fits_files = []
        self._show_stack_count_column = False
        self._reference_stacks = {}
        self.init_table()

    def init_table(self):
        configure_fits_table_widget(self, show_stack_count_column=False)
        self.verticalHeader().setVisible(True)
        self.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectItems)
        self.setSelectionMode(QTableWidget.SelectionMode.ExtendedSelection)
        self.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._show_context_menu)
        self.setSortingEnabled(True)
        self.setShowGrid(True)
        self.setGridStyle(Qt.PenStyle.SolidLine)
        self.itemSelectionChanged.connect(self._on_selection_changed)

    def populate_table(self, fits_files, show_stack_count_column=False):
        self.fits_files = fits_files
        self._show_stack_count_column = show_stack_count_column
        self.setColumnHidden(self.COUNT_COLUMN, not show_stack_count_column)
        self.blockSignals(True)  # Prevent selection events during repopulation
        self.clearSelection()
        self.setRowCount(0)  # Clear all rows
        # Sort by date_obs descending by default
        sorted_files = sorted(fits_files, key=lambda f: f.date_obs or '', reverse=True)
        self.setRowCount(len(sorted_files))
        self.verticalHeader().setDefaultSectionSize(30)
        stack_targets = {f.target for f in sorted_files if is_session_stack_fits_file(f)}
        self._reference_stacks = effective_reference_stacks(stack_targets) if stack_targets else {}
        for row, fits_file in enumerate(sorted_files):
            add_fits_file_to_table_row(self, row, fits_file)
            item = self.item(row, 0)
            if item:
                item.setData(
                    Qt.ItemDataRole.UserRole,
                    {"fits_file": fits_file, "is_file": True},
                )
                status = self._reference_stacks.get(norm_path(fits_file.path))
                if status:
                    how = "chosen" if status == "chosen" else "oldest stack, default"
                    item.setText(f"★ {item.text()}")
                    item.setToolTip(f"{fits_file.path}\nReference for region comparisons ({how})")
        # Set vertical header labels to row numbers (1-based)
        self.setVerticalHeaderLabels([str(i+1) for i in range(len(sorted_files))])
        apply_fits_table_striping(self)
        self.sortItems(1, Qt.SortOrder.DescendingOrder)
        self.blockSignals(False)

    def _apply_striping(self):
        apply_fits_table_striping(self)

    def _on_selection_changed(self):
        selected_indexes = self.selectedIndexes()
        valid_rows = set()
        selected_file_ids = []
        for index in selected_indexes:
            item = self.item(index.row(), 0)
            if item:
                data = item.data(Qt.ItemDataRole.UserRole)
                if data and 'is_file' in data and 'fits_file' in data:
                    valid_rows.add(index.row())
                    selected_file_ids.append(data['fits_file'].id)
        self.blockSignals(True)
        self.clearSelection()
        for row in valid_rows:
            for col in range(self.columnCount()):
                cell = self.item(row, col)
                if cell is not None:
                    cell.setSelected(True)
        self.blockSignals(False)
        self.selection_changed.emit(selected_file_ids)

    def get_selected_fits_file_ids(self):
        selected_rows = self.selectionModel().selectedRows()
        selected_file_ids = []
        for row in selected_rows:
            item = self.item(row.row(), 0)
            if item:
                data = item.data(Qt.ItemDataRole.UserRole)
                if data and 'is_file' in data and 'fits_file' in data:
                    selected_file_ids.append(data['fits_file'].id)
        return selected_file_ids

    def get_selected_fits_files(self):
        selected_file_ids = self.get_selected_fits_file_ids()
        return [f for f in self.fits_files if f.id in selected_file_ids]

    def clear_selection(self):
        self.clearSelection()

    def refresh_table(self):
        if self.fits_files:
            self.populate_table(
                self.fits_files,
                show_stack_count_column=self._show_stack_count_column,
            )

    def get_visible_file_count(self):
        """Return the number of file rows currently visible."""
        count = 0
        for row in range(self.rowCount()):
            item = self.item(row, 0)
            if item:
                data = item.data(Qt.ItemDataRole.UserRole)
                if data and 'is_file' in data:
                    count += 1
        return count

    def _format_platesolving_result(self, result):
        """Format platesolving result into a user-friendly message."""
        if result.success:
            success_msg = "Image successfully solved!\n\n"
            if result.ra_center is not None and result.dec_center is not None:
                success_msg += f"Center: RA={result.ra_center:.4f}°, Dec={result.dec_center:.4f}°\n"
            else:
                success_msg += "Center: Unknown\n"
            if result.pixel_scale is not None:
                success_msg += f"Pixel scale: {result.pixel_scale:.3f} arcsec/pixel\n"
            else:
                success_msg += "Pixel scale: Unknown\n"
            return success_msg
        else:
            return f"Could not solve image: {result.message}"

    def _on_platesolving_finished(self, result):
        """Handle platesolving completion."""
        if result.success:
            QMessageBox.information(self, "Platesolving Success", self._format_platesolving_result(result))
            # Emit signal to reload database
            self.platesolving_completed.emit()
        else:
            QMessageBox.warning(self, "Platesolving Failed", self._format_platesolving_result(result))

    def _set_reference_stack(self, fits_file, use: bool):
        """Use a session stack as REF of its target's region comparisons (or clear it), then
        optionally rebuild the latest REF / NEW / DIFF files in a console window."""
        if getattr(self, "_reference_thread", None) and self._reference_thread.isRunning():
            QMessageBox.warning(self, "Busy", "A reference update is already running.")
            return
        name = os.path.basename(fits_file.path)
        what = f"Use {name} as reference" if use else "Go back to the oldest stack as reference"
        reply = QMessageBox.question(
            self,
            "Reference stack",
            f"{what} for this target's region comparisons in its filter.\n\n"
            "Regenerate the latest REF / NEW / DIFF files now?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Yes,
        )
        if reply == QMessageBox.StandardButton.Cancel:
            return
        regenerate = reply == QMessageBox.StandardButton.Yes
        refresh = lambda: self.populate_table(self.fits_files, self._show_stack_count_column)

        if not regenerate:
            res = set_reference_stack(fits_file.path, use, lambda _m: None, lambda: False, regenerate=False)
            if not res.get("success"):
                QMessageBox.warning(self, "Reference stack", str(res.get("error")))
            refresh()
            return

        cw = ConsoleOutputWindow("Reference stack", self)
        cw.clear_output()
        cw.show_and_raise()
        self._reference_thread = JobThread(
            lambda log, should_cancel: set_reference_stack(fits_file.path, use, log, should_cancel)
        )
        self._reference_thread.output.connect(cw.append_text)

        def on_finished(res):
            cw.append_text("\n— Finished —\n")
            cw.close_button.setEnabled(True)
            if not res.get("success"):
                QMessageBox.warning(self, "Reference stack", str(res.get("error")))
            elif res.get("errors"):
                QMessageBox.warning(
                    self, "Reference stack",
                    f"{len(res['errors'])} error(s) while regenerating. See console.",
                )
            refresh()

        self._reference_thread.finished.connect(on_finished)
        cw.cancel_requested.connect(self._reference_thread.stop)
        self._reference_thread.start()

    def _show_context_menu(self, pos):
        selected_files = self.get_selected_fits_files()
        if len(selected_files) == 1:
            def show_header():
                fits_file = selected_files[0]
                try:
                    header = get_fits_header_as_json(fits_file.path)
                except Exception as e:
                    header = {"Error": str(e)}
                dlg = HeaderViewer(header, fits_file.path, self)
                dlg.exec()
            def show_image():
                fits_file = selected_files[0]
                fits_path = fits_file.path
                launch_viewer([fits_path])
            def solve_image():
                fits_file = selected_files[0]
                fits_path = fits_file.path
                # Create console output window
                self.console_window = ConsoleOutputWindow("Platesolving Console", self)
                self.console_window.show_and_raise()
                # Create and start the platesolving thread
                self.platesolving_thread = PlatesolvingThread(fits_path)
                self.platesolving_thread.output.connect(self.console_window.append_text)
                self.platesolving_thread.finished.connect(self._on_platesolving_finished)
                # Connect cancel button
                self.console_window.cancel_requested.connect(self.platesolving_thread.stop)
                self.platesolving_thread.start()
            
            def calibrate_and_compare():
                fits_file = selected_files[0]
                
                def show_file_in_viewer(file_path):
                    launch_viewer([file_path])
                
                def show_both_files_in_viewer(original_path, calibrated_path):
                    launch_viewer([original_path, calibrated_path])
                
                calibrate_and_compare_file(self, fits_file, show_image_callback=show_file_in_viewer, show_both_callback=show_both_files_in_viewer)
            
            def delete_file():
                delete_files_with_confirmation(self, selected_files, on_deletion_complete=self.database_refresh_requested.emit)
            
            reference_callback = None
            is_reference = False
            if is_session_stack_fits_file(selected_files[0]):
                reference_callback = lambda use: self._set_reference_stack(selected_files[0], use)
                is_reference = self._reference_stacks.get(norm_path(selected_files[0].path))

            menu = build_single_file_menu(self, show_header_callback=show_header, show_image_callback=show_image, solve_image_callback=solve_image, calibrate_and_compare_callback=calibrate_and_compare, delete_file_callback=delete_file, reference_callback=reference_callback, is_reference=is_reference)
        elif len(selected_files) > 1:
            from astropipes.gui.library.widgets.context_menus import platesolve_multiple_files
            def load_in_viewer():
                # Sort selected_files by date_obs (oldest to newest)
                sorted_files = sorted(selected_files, key=lambda f: f.date_obs or '')
                fits_paths = [f.path for f in sorted_files]
                launch_viewer(fits_paths)
            def platesolve_all():
                platesolve_multiple_files(self, selected_files, on_all_finished=lambda results: self.platesolving_completed.emit())
            def delete_files():
                delete_files_with_confirmation(self, selected_files, on_deletion_complete=self.database_refresh_requested.emit)
            menu = build_multi_file_menu(self, load_in_viewer_callback=load_in_viewer, platesolve_all_callback=platesolve_all, delete_files_callback=delete_files)
        else:
            menu = build_empty_menu(self)
        menu.exec(self.viewport().mapToGlobal(pos))

    def mouseDoubleClickEvent(self, event):
        item = self.itemAt(event.pos())
        if item:
            data = self.item(item.row(), 0).data(Qt.ItemDataRole.UserRole)
            if data and 'is_file' in data and 'fits_file' in data:
                fits_file = data['fits_file']
                fits_path = fits_file.path
                launch_viewer([fits_path])
        super().mouseDoubleClickEvent(event) 