"""Define and persist regions of interest from the FITS viewer."""

import json

from PyQt6.QtWidgets import QDialog, QInputDialog, QMessageBox

from astropipes.db import get_db_manager
from astropipes.core.naming import normalize_object_name
from astropipes.core.paths import is_session_stack_fits_file
from astropipes.gui.library.dialogs.follow_up_filter import FollowUpFilterDialog
from astropipes.regions.geometry import SkyRegion, pixel_bbox_for_region, region_in_image_field
from astropipes.regions.views import target_from_fits_path


class RegionOfInterestMixin:
    """Save sky regions drawn on platesolved images."""

    def on_define_roi_toggled(self, checked):
        has_wcs = self.wcs is not None
        if has_wcs and hasattr(self.wcs, "has_celestial"):
            has_wcs = self.wcs.has_celestial
        if checked and not has_wcs:
            QMessageBox.warning(
                self,
                "No WCS",
                "Platesolve this image before defining a region of interest.",
            )
            if hasattr(self, "define_roi_action"):
                self.define_roi_action.setChecked(False)
            return
        if checked and getattr(self, "zoom_region_action", None):
            self.zoom_region_action.blockSignals(True)
            self.zoom_region_action.setChecked(False)
            self.zoom_region_action.blockSignals(False)
            self.on_zoom_region_toggled(False)
        self._define_roi_mode = checked
        self.image_label.set_define_roi_mode(checked)
        if not checked:
            self.image_label.clear_define_roi_rect()

    def show_regions_in_field(self):
        """Show database regions of interest that overlap the current image field."""
        has_wcs = self.wcs is not None
        if has_wcs and hasattr(self.wcs, "has_celestial"):
            has_wcs = self.wcs.has_celestial
        if not has_wcs:
            QMessageBox.warning(
                self,
                "No WCS",
                "Platesolve this image before showing regions in the field.",
            )
            return
        if not self.loaded_files or self.current_file_index < 0:
            return
        if self.image_data is None:
            return

        self._roi_field_overlay_active = True
        items = self._compute_roi_field_overlay_items()
        if not items:
            self._roi_field_overlay = None
            self._roi_field_overlay_active = False
            QMessageBox.information(
                self,
                "No regions",
                "No saved regions of interest overlap this image field.",
            )
            if hasattr(self, "overlay_toolbar_controller"):
                self.overlay_toolbar_controller.update_overlay_button_visibility()
            self.image_label.update()
            return

        self._roi_field_overlay = items
        if hasattr(self, "overlay_toolbar_controller"):
            self.overlay_toolbar_controller._roi_field_visible = True
            self.overlay_toolbar_controller.roi_field_toggle_action.setChecked(True)
            self.overlay_toolbar_controller.update_overlay_button_visibility()
        self.image_label.update()

    def refresh_roi_field_overlay(self):
        """Recompute field ROI overlay after switching images (if active)."""
        if not getattr(self, "_roi_field_overlay_active", False):
            return
        if self.image_data is None or self.wcs is None:
            self._roi_field_overlay = None
            if hasattr(self, "overlay_toolbar_controller"):
                self.overlay_toolbar_controller.update_overlay_button_visibility()
            self.image_label.update()
            return
        has_wcs = getattr(self.wcs, "has_celestial", True)
        if not has_wcs:
            self._roi_field_overlay = None
            if hasattr(self, "overlay_toolbar_controller"):
                self.overlay_toolbar_controller.update_overlay_button_visibility()
            self.image_label.update()
            return
        items = self._compute_roi_field_overlay_items()
        self._roi_field_overlay = items if items else None
        if hasattr(self, "overlay_toolbar_controller"):
            self.overlay_toolbar_controller.update_overlay_button_visibility()
        self.image_label.update()

    def _compute_roi_field_overlay_items(self):
        """Return list of (region_name, (x0, y0, x1, y1)) in image pixel coordinates."""
        fits_path = self.loaded_files[self.current_file_index]
        shape = self.image_data.shape
        db = get_db_manager()
        items = []
        for region in db.get_all_regions():
            sky = SkyRegion(
                ra_min=region.ra_min,
                ra_max=region.ra_max,
                dec_min=region.dec_min,
                dec_max=region.dec_max,
            )
            if not region_in_image_field(fits_path, sky):
                continue
            bbox = pixel_bbox_for_region(self.wcs, sky, shape)
            if bbox is None:
                continue
            items.append((region.name, bbox))
        return items

    def _current_header_value(self, key):
        """Return a keyword of the current image header as a stripped string, or None."""
        h = getattr(self, "_current_header", None)
        if not h:
            return None
        try:
            if isinstance(h, str):
                h = json.loads(h)
            value = h.get(key)
            if isinstance(value, (tuple, list)):
                value = value[0]
        except Exception:
            return None
        if value is None:
            return None
        value = str(value).strip()
        return value or None

    def _confirm_follow_up(self, target):
        """
        Warn when target is not flagged for follow-up. Returns True to go on saving the
        region (Ignore, or target now flagged), False to cancel.
        """
        db = get_db_manager()
        if db.follow_up_is_flagged(target):
            return True

        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("Target not followed up")
        box.setText(
            f"Target '{target}' is not flagged for follow-up.\n\n"
            "Its regions of interest only get views from session stacks, which are "
            "generated for followed-up targets, and automatic processing ignores it."
        )
        ignore_btn = box.addButton("Ignore", QMessageBox.ButtonRole.AcceptRole)
        mark_btn = box.addButton(
            "Mark current Target as Followed up", QMessageBox.ButtonRole.ActionRole
        )
        cancel_btn = box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(mark_btn)
        box.setEscapeButton(cancel_btn)
        box.exec()

        clicked = box.clickedButton()
        if clicked is ignore_btn:
            return True
        if clicked is not mark_btn:
            return False

        raw = [f for f in db.get_files_by_target(target) if not is_session_stack_fits_file(f)]
        filters = {(f.filter_name or "Unknown") for f in raw}
        current_filter = self._current_header_value("FILTER")
        if current_filter:
            filters.add(current_filter)
        filters = sorted(filters) or ["Unknown"]

        dlg = FollowUpFilterDialog(
            self, target, filters, preselected=[current_filter] if current_filter else None
        )
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return False
        selected = dlg.selected_filters()
        if not selected:
            QMessageBox.warning(self, "No selection", "Select at least one filter.")
            return False
        try:
            db.follow_up_set_filters(target, selected)
        except Exception as e:
            QMessageBox.critical(self, "Follow-up flag failed", str(e))
            return False
        return True

    def on_roi_region_selected(self, img_x0, img_y0, img_x1, img_y1):
        width = abs(img_x1 - img_x0)
        height = abs(img_y1 - img_y0)
        if width < 5 or height < 5:
            QMessageBox.information(self, "Region too small", "Draw a larger rectangle.")
            if hasattr(self, "define_roi_action"):
                self.define_roi_action.setChecked(False)
            return
        try:
            sky = SkyRegion.from_pixel_rect(self.wcs, img_x0, img_y0, img_x1, img_y1)
        except Exception as e:
            QMessageBox.critical(self, "WCS error", f"Could not convert region to sky coordinates:\n{e}")
            if hasattr(self, "define_roi_action"):
                self.define_roi_action.setChecked(False)
            return

        name, ok = QInputDialog.getText(
            self,
            "Region of interest",
            "Name for this region:",
        )
        if not ok or not name.strip():
            if hasattr(self, "define_roi_action"):
                self.define_roi_action.setChecked(False)
            return

        target = target_from_fits_path(self.loaded_files[self.current_file_index])
        if not target:
            obj = self._current_header_value("OBJECT")
            if obj:
                target = normalize_object_name(obj)
        if not target:
            target, ok2 = QInputDialog.getText(
                self,
                "Target",
                "Target name for this region:",
            )
            if not ok2 or not target.strip():
                if hasattr(self, "define_roi_action"):
                    self.define_roi_action.setChecked(False)
                return
            target = normalize_object_name(target.strip())

        if not self._confirm_follow_up(target):
            if hasattr(self, "define_roi_action"):
                self.define_roi_action.setChecked(False)
            return

        fits_path = self.loaded_files[self.current_file_index]
        try:
            db = get_db_manager()
            db.add_region_of_interest(
                name=name.strip(),
                target=target,
                ra_min=sky.ra_min,
                ra_max=sky.ra_max,
                dec_min=sky.dec_min,
                dec_max=sky.dec_max,
                defined_from_path=fits_path,
            )
            QMessageBox.information(
                self,
                "Region saved",
                f"Region '{name.strip()}' saved for target '{target}'.",
            )
        except Exception as e:
            err = str(e)
            if "uq_region_target_name" in err or "UNIQUE" in err.upper():
                QMessageBox.warning(
                    self,
                    "Duplicate name",
                    f"A region named '{name.strip()}' already exists for target '{target}'.",
                )
            else:
                QMessageBox.critical(self, "Save failed", err)
        if hasattr(self, "define_roi_action"):
            self.define_roi_action.setChecked(False)
