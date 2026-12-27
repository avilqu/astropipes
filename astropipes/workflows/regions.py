"""
Region-of-interest workflows: PNG views of regions on session stacks (recorded in the library),
and export of the REF / NEW / DIFF images per region and filter, for the latest session or for
all follow-up targets. REF is the oldest stack in
NEW's filter, unless a stack was chosen as reference for the target and filter.
"""

import os
import re
import shutil
from datetime import datetime
from pathlib import Path
from typing import List, Tuple

from astropy.io import fits

from astropipes.config import settings
from astropipes.core import paths
from astropipes.core.naming import normalize_object_name
from astropipes.db import get_db_manager
from astropipes.fits.metadata import binning_from_header, parse_date_obs
from astropipes.processing.difference import difference_region, write_difference_fits
from astropipes.regions.geometry import SkyRegion, crop_region_from_fits, region_in_image_field
from astropipes.regions.views import (
    png_filename_for_stack,
    region_view_stretch_limits,
    render_difference_png,
    render_region_png,
)
from astropipes.workflows.sessions import group_files_by_session, norm_path


def generate_views_for_region(
    region,
    stack_files: list,
    log=None,
    should_cancel=None,
    *,
    skip_existing: bool = True,
) -> dict:
    """
    Generate PNGs for all stack_files that contain region. Returns summary dict.
    stack_files: list of FitsFile-like objects with .path, .date_obs, .filter_name
    """
    log = log or (lambda m: None)
    should_cancel = should_cancel or (lambda: False)
    sky = SkyRegion(
        ra_min=region.ra_min,
        ra_max=region.ra_max,
        dec_min=region.dec_min,
        dec_max=region.dec_max,
    )
    out_dir = paths.region_views_path_for_region(region.target, region.name)
    out_dir.mkdir(parents=True, exist_ok=True)

    eligible = []
    for f in stack_files:
        if should_cancel():
            break
        path = getattr(f, "path", None) or f
        if not path or not os.path.isfile(path):
            continue
        if not region_in_image_field(path, sky):
            continue
        eligible.append(f)

    if not eligible:
        return {"generated": 0, "skipped": 0, "errors": []}

    crops_data = []
    for f in eligible:
        path = f.path
        crop = crop_region_from_fits(path, sky)
        if crop is not None:
            crops_data.append((f, crop))

    if not crops_data:
        return {"generated": 0, "skipped": 0, "errors": ["No valid crops"]}

    limits = region_view_stretch_limits([c for _, c in crops_data])
    db = get_db_manager()
    generated = 0
    skipped = 0
    errors = []

    for (f, _crop), (dmin, dmax, crop, out_lo, out_hi) in zip(crops_data, limits):
        if should_cancel():
            break
        png_name = png_filename_for_stack(
            region.name, f.date_obs, f.filter_name, f.path
        )
        png_path = str(out_dir / png_name)
        if skip_existing and os.path.isfile(png_path):
            skipped += 1
            db.add_or_update_region_view(
                region.id, f.path, png_path, f.date_obs, dmin, dmax
            )
            continue
        try:
            render_region_png(crop, dmin, dmax, png_path, out_low=out_lo, out_high=out_hi)
            db.add_or_update_region_view(
                region.id, f.path, png_path, f.date_obs, dmin, dmax
            )
            generated += 1
            log(f"  ✓ {png_name}\n")
        except Exception as e:
            errors.append((f.path, str(e)))
            log(f"  ✗ {os.path.basename(f.path)}: {e}\n")

    return {"generated": generated, "skipped": skipped, "errors": errors}


def update_region_views_for_new_stacks(target, new_stack_paths, dest_dir: Path, log, should_cancel) -> dict:
    """
    PNG views of the target's regions on all of its session stacks (only missing PNGs are
    written; the stretch stays shared across all stacks), then, for each region seen on one of
    new_stack_paths, copy the reference view (REF, see _reference_view) and the newest view on a new stack (NEW) into
    dest_dir, overwriting earlier copies.
    """
    results = {"success": True, "regions": 0, "generated": 0, "exported": 0, "errors": []}
    db = get_db_manager()
    regions = [r for r in db.get_all_regions() if r.target == target]
    if not regions:
        log(f"No regions of interest defined for {target}.\n")
        return results
    stacks = [f for f in db.get_files_by_target(target) if paths.is_session_stack_fits_file(f)]
    new_paths = {norm_path(p) for p in new_stack_paths}
    dest_dir.mkdir(parents=True, exist_ok=True)

    for region in regions:
        if should_cancel():
            results["cancelled"] = True
            break
        log(f"Region: {region.name}\n")
        sub = generate_views_for_region(region, stacks, log=log, should_cancel=should_cancel)
        results["regions"] += 1
        results["generated"] += sub.get("generated", 0)
        results["errors"].extend((region.name, err) for err in sub.get("errors", []))

        views = [
            v for v in db.get_region_views(region.id) if v.png_path and os.path.isfile(v.png_path)
        ]
        new_views = [
            v for v in views if v.stack_fits_path and norm_path(v.stack_fits_path) in new_paths
        ]
        if not new_views:
            continue
        views.sort(key=_view_sort_key)
        for filter_name, new_view in _newest_view_per_filter(new_views):
            log(f"  {filter_name or 'no filter'}:\n")
            ref_view = _reference_view(views, new_view, region.target, log)
            copied, errs = export_region_pair(region, ref_view, new_view, dest_dir, log)
            results["exported"] += copied
            results["errors"].extend(errs)

    return results


def _view_sort_key(view) -> datetime:
    if view.date_obs:
        return view.date_obs
    try:
        return datetime.fromtimestamp(os.path.getmtime(view.png_path))
    except OSError:
        return datetime.min


def _newest_view_per_filter(views):
    """[(filter, newest view in that filter)] for views, by filter name (stack FITS header)."""
    newest = {}
    for v in sorted(views, key=_view_sort_key):
        newest[_stack_filter(v.stack_fits_path)] = v
    return sorted(newest.items())


def _stack_filter(stack_fits_path) -> str:
    """Filter of a session stack from its FITS header (the library row only says it is a stack)."""
    try:
        return str(fits.getheader(stack_fits_path, ext=0).get("FILTER") or "").strip()
    except Exception:
        return ""


def _reference_view(views, new_view, target, log=None):
    """
    REF view for new_view among the date-sorted views: the view on the stack chosen as
    reference for target in new_view's filter ("Use as reference"), if there is one other than
    new_view; otherwise the oldest view in that filter, or the oldest of all if none.
    With log, the choice is logged.
    """
    new_filter = _stack_filter(new_view.stack_fits_path)
    ref = None
    if new_filter:
        pinned = norm_path(get_db_manager().get_reference_stack(target, new_filter))
        if pinned and pinned != norm_path(new_view.stack_fits_path):
            ref = next((v for v in views if norm_path(v.stack_fits_path) == pinned), None)
        if ref is None:
            ref = next((v for v in views if _stack_filter(v.stack_fits_path) == new_filter), None)
    ref = ref or views[0]
    if log:
        _log_reference(log, ref, target)
    return ref


def _is_reference_stack(stack_path, target) -> bool:
    """True if stack_path is the stack chosen as reference for target in its filter."""
    filter_name = _stack_filter(stack_path)
    if not filter_name:
        return False
    pinned = get_db_manager().get_reference_stack(target, filter_name)
    return bool(pinned) and norm_path(pinned) == norm_path(stack_path)


def _log_reference(log, ref_view, target):
    reason = "reference" if _is_reference_stack(ref_view.stack_fits_path, target) else "oldest"
    log(f"    REF: {os.path.basename(ref_view.stack_fits_path)} ({reason})\n")


_EXPORT_ROLES = ("REF", "NEW", "DIFF")


def _safe_name_part(text) -> str:
    """Text made safe for a file name (spaces and path separators become underscores)."""
    return re.sub(r"[^\w\-.]+", "_", str(text)).strip("_")


def _safe_region_name(region_name: str) -> str:
    safe = region_name
    for ch in ("/", "\\"):
        safe = safe.replace(ch, "_")
    return safe


def _view_stack_info(view) -> dict:
    """Night date (YYYY-MM-DD), filter and binning of the session stack behind a region view,
    from its FITS header (DATE-OBS falls back to the view's date). Missing values are ''."""
    header = {}
    try:
        header = fits.getheader(view.stack_fits_path, ext=0)
    except Exception:
        pass
    date_obs = parse_date_obs(header.get("DATE-OBS")) or view.date_obs
    return {
        "date": f"{date_obs:%Y-%m-%d}" if date_obs else "",
        "filter": _safe_name_part(header.get("FILTER") or ""),
        "binning": f"bin{binning_from_header(header)}" if header else "",
    }


def _region_export_prefix(region_name: str, filter_part: str, role: str) -> str:
    """'<Region>-<Filter>-<ROLE>', or '<Region>-<ROLE>' when the filter is unknown."""
    safe = _safe_region_name(region_name)
    return f"{safe}-{filter_part}-{role}" if filter_part else f"{safe}-{role}"


def _region_export_stems(region_name: str, ref: dict, new: dict) -> dict:
    """
    File stems (no extension) of a region's exported views, by role, e.g.
      NGC 2997 - 01-L-DIFF_2026-12-20_vs_2026-11-02_bin2x2
      NGC 2997 - 01-L-NEW_2026-12-20_bin2x2
      NGC 2997 - 01-L-REF_2026-11-02_bin2x2
    Region, filter and role come first, so files sort by region, then filter, then
    DIFF / NEW / REF. ref and new are _view_stack_info() of the two views. DIFF is on REF's
    pixels, so it carries REF's binning.
    """
    filter_part = new["filter"] or ref["filter"]

    def stem(role, *parts):
        return "_".join([_region_export_prefix(region_name, filter_part, role)] + [p for p in parts if p])

    dates = f"{new['date']}_vs_{ref['date']}" if new["date"] and ref["date"] else new["date"]
    return {
        "REF": stem("REF", ref["date"], ref["binning"]),
        "NEW": stem("NEW", new["date"], new["binning"]),
        "DIFF": stem("DIFF", dates, ref["binning"]),
    }


def _remove_region_exports(region_name: str, filter_part: str, dest_dir: Path, log):
    """
    Delete a region's earlier REF / NEW / DIFF files of one filter (filter_part, as in the file
    names) in dest_dir, whatever nights they came from, so a regenerated set doesn't sit next to
    a stale one. Files of the region's other filters are kept. Also removes files of that filter
    named the earlier way (<Region>-REF_<date>_<Filter>_bin…), and <Region>-REF.png style files,
    which don't say their filter.
    """
    if not dest_dir.is_dir():
        return
    region = re.escape(_safe_region_name(region_name))
    roles = f"(?:{'|'.join(_EXPORT_ROLES)})"
    filt = re.escape(filter_part)
    date = r"\d{4}-\d{2}-\d{2}"
    dates = rf"_{date}(?:_vs_{date})?"
    tail = r"(?:_\d+)?\.(?:png|fits)"
    current = rf"{region}-{filt + '-' if filter_part else ''}{roles}(?:{dates})?(?:_bin\d+x\d+)?"
    earlier = rf"{region}-{roles}(?:{dates}{'_' + filt if filter_part else ''}(?:_bin\d+x\d+)?)?"
    pattern = re.compile(rf"(?:{current}|{earlier}){tail}")
    for entry in dest_dir.iterdir():
        if pattern.fullmatch(entry.name):
            try:
                entry.unlink()
            except OSError as e:
                log(f"    ! Could not remove {entry.name}: {e}\n")


def export_region_pair(region, ref_view, new_view, dest_dir: Path, log, *, diff_fits=True):
    """
    Copy a region's REF and NEW view PNGs into dest_dir, then write their difference image
    (DIFF .png, and .fits when diff_fits, see write_region_difference). File names carry each
    stack's date, filter and binning (see _region_export_stems). The region's earlier files in
    NEW's filter in dest_dir are replaced (see _remove_region_exports), so dest_dir holds at most
    one REF / NEW / DIFF set per region and filter.
    Returns (number copied, [(region name, error)]).
    """
    copied = 0
    errors = []
    ref_info = _view_stack_info(ref_view)
    new_info = _view_stack_info(new_view)
    stems = _region_export_stems(region.name, ref_info, new_info)
    _remove_region_exports(region.name, new_info["filter"], dest_dir, log)
    new_copied = False
    for role, view in (("REF", ref_view), ("NEW", new_view)):
        dest = dest_dir / f"{stems[role]}.png"
        try:
            shutil.copy2(Path(view.png_path), dest)
            copied += 1
            log(f"    → {dest.name}\n")
            new_copied = new_copied or role == "NEW"
        except OSError as e:
            errors.append((region.name, str(e)))
            log(f"    ✗ {role}: {e}\n")
    if new_copied and settings.REGION_DIFF_ENABLED:
        write_region_difference(
            region, ref_view, new_view, dest_dir / stems["DIFF"], log,
            write_fits=diff_fits,
        )
    return copied, errors


def write_region_difference(region, ref_view, new_view, dest_stem: Path, log, *, write_fits=True) -> bool:
    """
    Difference image NEW − REF of a region, from the session stacks behind the two views, as
    dest_stem.png (stretched to ±REGION_DIFF_STRETCH_SIGMA times the noise) and, with write_fits,
    dest_stem.fits.
    Problems are logged, not raised: the REF / NEW pair stays usable without a difference.
    """
    if norm_path(ref_view.stack_fits_path) == norm_path(new_view.stack_fits_path):
        return False
    ref_filter = _stack_filter(ref_view.stack_fits_path)
    new_filter = _stack_filter(new_view.stack_fits_path)
    if ref_filter != new_filter:
        log(f"    ! No difference image: REF is {ref_filter or '?'}, NEW is {new_filter or '?'}\n")
        return False
    sky = SkyRegion(
        ra_min=region.ra_min,
        ra_max=region.ra_max,
        dec_min=region.dec_min,
        dec_max=region.dec_max,
    )
    result = difference_region(ref_view.stack_fits_path, new_view.stack_fits_path, sky)
    if not result["success"]:
        log(f"    ! No difference image: {result['error']}\n")
        return False
    png_path = dest_stem.with_name(dest_stem.name + ".png")
    fits_path = dest_stem.with_name(dest_stem.name + ".fits")
    try:
        render_difference_png(result["diff"], result["noise"], str(png_path), settings.REGION_DIFF_STRETCH_SIGMA)
        if write_fits:
            write_difference_fits(result, str(fits_path), ref_view.stack_fits_path, new_view.stack_fits_path, ref_filter)
    except Exception as e:
        log(f"    ✗ DIFF: {e}\n")
        return False
    flags = ", ".join(result["flags"])
    log(
        f"    → {png_path.name} (FWHM {result['fwhm_ref']:.1f} / {result['fwhm_new']:.1f} px, "
        f"scale {result['flux_scale']:.2f}{', ' + flags if flags else ''})\n"
    )
    return True


def _stack_in_session_window(stack, session_start: datetime, session_end: datetime) -> bool:
    if not stack.date_obs:
        return False
    return session_start <= stack.date_obs <= session_end


def run_latest_regions_update(log=None, should_cancel=None) -> dict:
    """
    Find the latest observing session, its session stacks and region views, then copy
    the reference (see _reference_view) and newest PNG per region and filter into PROCESSED_PATH/regions/ (flat folder),
    as <Region>-<Filter>-REF_… / -NEW_… / -DIFF_… (see _region_export_stems) for easy alphabetical
    browsing, replacing the earlier set of each region and filter.
    """
    log = log or (lambda _m: None)
    db = get_db_manager()
    all_files = db.get_all_fits_files()
    raw_files = [f for f in all_files if not paths.is_session_stack_fits_file(f) and f.date_obs]
    if not raw_files:
        return {"success": False, "error": "No light frames with DATE-OBS in the database."}

    sessions = group_files_by_session(raw_files)
    if not sessions:
        return {"success": False, "error": "Could not determine observing sessions."}

    last_session = sessions[-1]
    session_start = min(f.date_obs for f in last_session)
    session_end = max(f.date_obs for f in last_session)
    session_date = session_start.date()

    stacks = [
        f
        for f in all_files
        if paths.is_session_stack_fits_file(f)
        and _stack_in_session_window(f, session_start, session_end)
    ]
    if not stacks:
        return {
            "success": False,
            "error": (
                f"No session stacks found for the latest session "
                f"({session_date.isoformat()}, {session_start} – {session_end})."
            ),
        }

    regions = db.get_all_regions()
    if not regions:
        return {"success": False, "error": "No regions of interest defined."}

    dest_dir = Path(paths.work_dir("regions"))
    dest_dir.mkdir(parents=True, exist_ok=True)

    log(
        f"Latest session: {session_date.isoformat()} "
        f"({len(last_session)} light frame(s), {len(stacks)} stack(s))\n"
    )
    log(f"Output folder: {dest_dir}\n\n")

    copied = 0
    skipped_regions = 0
    errors: List[Tuple[str, str]] = []

    for region in regions:
        sky = SkyRegion(
            ra_min=region.ra_min,
            ra_max=region.ra_max,
            dec_min=region.dec_min,
            dec_max=region.dec_max,
        )
        session_stacks_for_region = [
            s for s in stacks if s.path and region_in_image_field(s.path, sky)
        ]
        if not session_stacks_for_region:
            continue

        region_stack_paths = {norm_path(s.path) for s in session_stacks_for_region if s.path}

        all_views = [
            v
            for v in db.get_region_views(region.id)
            if v.png_path and os.path.isfile(v.png_path)
        ]
        session_views = [
            v
            for v in all_views
            if not v.stack_fits_path
            or norm_path(v.stack_fits_path) in region_stack_paths
        ]
        if not session_views:
            skipped_regions += 1
            log(f"  {region.name} ({region.target}): no PNG views for this session — skipped\n")
            continue

        all_views.sort(key=_view_sort_key)
        newest_per_filter = _newest_view_per_filter(session_views)

        log(
            f"  {region.name} ({region.target}): "
            f"{len(session_views)} session view(s), {len(all_views)} total — copying REF + NEW for "
            f"{', '.join(f or 'no filter' for f, _ in newest_per_filter)}\n"
        )
        for filter_name, new_view in newest_per_filter:
            log(f"   {filter_name or 'no filter'}:\n")
            ref_view = _reference_view(all_views, new_view, region.target, log)
            n, errs = export_region_pair(region, ref_view, new_view, dest_dir, log, diff_fits=False)
            copied += n
            errors.extend(errs)

    if copied == 0 and not errors:
        return {
            "success": False,
            "error": "No region view PNGs found for stacks from the latest session.",
            "session_date": session_date.isoformat(),
            "skipped_regions": skipped_regions,
        }

    return {
        "success": True,
        "session_date": session_date.isoformat(),
        "session_start": session_start,
        "session_end": session_end,
        "stacks": len(stacks),
        "copied": copied,
        "skipped_regions": skipped_regions,
        "dest_dir": str(dest_dir),
        "errors": errors,
    }



def run_all_regions_update(log=None, should_cancel=None) -> dict:
    """
    For every region of every follow-up target, write the missing PNG views on its session
    stacks, then copy the reference (see _reference_view) and newest view of each filter into
    PROCESSED_PATH/regions/ (flat folder) with their difference image, replacing the earlier set
    of each region and filter (see export_region_pair).
    """
    log = log or (lambda _m: None)
    should_cancel = should_cancel or (lambda: False)
    db = get_db_manager()
    targets = set(db.follow_up_get_targets())
    if not targets:
        return {"success": False, "error": "No targets are flagged for follow-up."}
    regions = [r for r in db.get_all_regions() if r.target in targets]
    if not regions:
        return {"success": False, "error": "No regions of interest defined for the follow-up targets."}

    dest_dir = Path(paths.work_dir("regions"))
    dest_dir.mkdir(parents=True, exist_ok=True)
    log(f"{len(regions)} region(s) on {len(targets)} follow-up target(s)\n")
    log(f"Output folder: {dest_dir}\n\n")

    results = {
        "success": True, "regions": 0, "generated": 0, "copied": 0, "skipped_regions": 0,
        "dest_dir": str(dest_dir), "errors": [],
    }
    stacks_by_target = {}
    for region in sorted(regions, key=lambda r: (r.target, r.name)):
        if should_cancel():
            results["cancelled"] = True
            break
        if region.target not in stacks_by_target:
            stacks_by_target[region.target] = [
                f for f in db.get_files_by_target(region.target) if paths.is_session_stack_fits_file(f)
            ]
        log(f"  {region.name} ({region.target})\n")
        sub = generate_views_for_region(
            region, stacks_by_target[region.target], log=log, should_cancel=should_cancel
        )
        results["generated"] += sub.get("generated", 0)
        results["errors"].extend((region.name, err) for err in sub.get("errors", []))

        views = sorted(
            (v for v in db.get_region_views(region.id) if v.png_path and os.path.isfile(v.png_path)),
            key=_view_sort_key,
        )
        if not views:
            results["skipped_regions"] += 1
            log("    no PNG views (no session stack covers it) — skipped\n")
            continue
        results["regions"] += 1
        for filter_name, new_view in _newest_view_per_filter(views):
            log(f"   {filter_name or 'no filter'}:\n")
            ref_view = _reference_view(views, new_view, region.target, log)
            n, errs = export_region_pair(region, ref_view, new_view, dest_dir, log, diff_fits=False)
            results["copied"] += n
            results["errors"].extend(errs)
    return results


def _stack_target_and_filter(stack_path):
    """(target, filter) of a session stack: target from the library row (OBJECT header if the
    file isn't in the library), filter from the FITS header. Either may be empty."""
    row = get_db_manager().get_fits_file_by_path(stack_path)
    target = (row.target if row else None) or ""
    if not target:
        try:
            obj = fits.getheader(stack_path, ext=0).get("OBJECT")
            target = normalize_object_name(str(obj)) if obj else ""
        except Exception:
            target = ""
    return target, _stack_filter(stack_path)


def _night_folder_date(target, date_obs):
    """Start date of the observing night that contains date_obs (as for the watcher's
    regions/<night> folders), from the target's light frames."""
    raw = [
        f for f in get_db_manager().get_files_by_target(target)
        if f.date_obs and not paths.is_session_stack_fits_file(f)
    ]
    for session in group_files_by_session(raw):
        if session[0].date_obs <= date_obs <= session[-1].date_obs:
            return session[0].date_obs
    return date_obs


def regenerate_latest_comparisons(target, filter_name, log, should_cancel) -> dict:
    """
    For each region of target, rebuild REF / NEW / DIFF for its newest view in filter_name, in
    PROCESSED_PATH/regions/<night of that view>/ (overwriting), with the current reference.
    """
    results = {"success": True, "regions": 0, "exported": 0, "errors": []}
    db = get_db_manager()
    regions = [r for r in db.get_all_regions() if r.target == target]
    if not regions:
        log(f"No regions of interest defined for {target}.\n")
        return results
    for region in regions:
        if should_cancel():
            results["cancelled"] = True
            break
        views = [
            v for v in db.get_region_views(region.id) if v.png_path and os.path.isfile(v.png_path)
        ]
        views.sort(key=_view_sort_key)
        in_filter = [v for v in views if _stack_filter(v.stack_fits_path) == filter_name]
        if not in_filter:
            log(f"Region: {region.name} — no {filter_name} views, skipped\n")
            continue
        new_view = in_filter[-1]
        night = _night_folder_date(target, _view_sort_key(new_view))
        dest_dir = Path(paths.work_dir("regions", f"{night:%Y-%m-%d}"))
        dest_dir.mkdir(parents=True, exist_ok=True)
        log(f"Region: {region.name} → {dest_dir}\n")
        log(f"    NEW: {os.path.basename(new_view.stack_fits_path)}\n")
        ref_view = _reference_view(views, new_view, target, log)
        copied, errs = export_region_pair(region, ref_view, new_view, dest_dir, log)
        results["regions"] += 1
        results["exported"] += copied
        results["errors"].extend(errs)
    return results


def set_reference_stack(stack_path, use: bool, log, should_cancel, *, regenerate=True) -> dict:
    """
    Use the session stack at stack_path as the REF of its target's region comparisons in its
    filter (use=True), or go back to the oldest stack (use=False, only if stack_path is the
    current reference). Then, with regenerate, rebuild the latest comparisons.
    """
    target, filter_name = _stack_target_and_filter(stack_path)
    if not target or not filter_name:
        return {"success": False, "error": f"No target or filter for {os.path.basename(stack_path)}."}
    db = get_db_manager()
    if use:
        db.set_reference_stack(target, filter_name, norm_path(stack_path))
        log(f"Reference for {target} ({filter_name}): {os.path.basename(stack_path)}\n\n")
    else:
        if _is_reference_stack(stack_path, target):
            db.clear_reference_stack(target, filter_name)
        log(f"Reference for {target} ({filter_name}): oldest stack\n\n")
    result = {"success": True, "target": target, "filter": filter_name}
    if regenerate:
        result.update(regenerate_latest_comparisons(target, filter_name, log, should_cancel))
    return result


def is_reference_stack(stack_path) -> bool:
    """True if the session stack at stack_path is the chosen reference of its target and filter."""
    target, _ = _stack_target_and_filter(stack_path)
    return bool(target) and _is_reference_stack(stack_path, target)


def effective_reference_stacks(targets) -> dict:
    """
    {normalized stack path: "chosen" | "oldest"} for the reference stack of each target and
    filter: the stack chosen with "Use as reference" if its file exists, otherwise the oldest
    session stack in that filter (the default REF; a region it doesn't cover uses the oldest
    stack that does).
    """
    db = get_db_manager()
    result = {}
    for target in targets:
        if not target:
            continue
        by_filter = {}
        for f in db.get_files_by_target(target):
            if f.path and f.date_obs and paths.is_session_stack_fits_file(f) and os.path.isfile(f.path):
                filter_name = _stack_filter(f.path)
                if filter_name:
                    by_filter.setdefault(filter_name, []).append(f)
        for filter_name, stacks in by_filter.items():
            pinned = db.get_reference_stack(target, filter_name)
            if pinned and os.path.isfile(pinned):
                result[norm_path(pinned)] = "chosen"
            else:
                result[norm_path(min(stacks, key=lambda f: f.date_obs).path)] = "oldest"
    return result
