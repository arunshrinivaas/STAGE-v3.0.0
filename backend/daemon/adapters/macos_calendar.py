"""MacOS Calendar Adapter for STAGE Local Daemon.
Integrates with Apple Calendar via native osascript (AppleScript/JXA).
Supports listing calendars, searching events, reading, creating, updating, and deleting events.
Includes an in-memory mock mode for automated test suites.
"""

import json
import logging
import subprocess
import sys
import uuid
from datetime import datetime
from typing import Dict, Any, List, Optional
from daemon.adapters.base import BaseDeviceAdapter

logger = logging.getLogger("macos_calendar_adapter")


class MacOSCalendarAdapter(BaseDeviceAdapter):
    """Adapter for Apple Calendar operations on macOS."""

    def __init__(self, mock_mode: bool = False):
        self._mock_mode = mock_mode or (sys.platform != "darwin")
        # In-memory store for mock/CI testing
        self._mock_events: Dict[str, Dict[str, Any]] = {}
        self._mock_calendars: List[str] = ["STAGE Calendar", "Personal", "Work"]

    @property
    def name(self) -> str:
        return "calendar"

    @property
    def is_read_only(self) -> bool:
        return False

    async def status(self) -> Dict[str, Any]:
        return {
            "adapter": "calendar",
            "supported": True,
            "mock_mode": self._mock_mode,
            "calendars": await self.list_calendars(),
        }

    async def search(self, params: Dict[str, Any]) -> Dict[str, Any]:
        results = await self.search_events(params)
        return {"adapter": "calendar", "count": len(results), "events": results}

    async def read(self, params: Dict[str, Any]) -> Dict[str, Any]:
        event = await self.read_event(params)
        return {"adapter": "calendar", "event": event}

    def _run_osascript(self, script: str, args: List[str] = None) -> str:
        """Execute parameterized osascript safely via subprocess without shell interpolation."""
        cmd = ["/usr/bin/osascript", "-e", script]
        if args:
            cmd.extend([str(a) for a in args])
        try:
            res = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=10.0)
            if res.returncode != 0:
                err_msg = res.stderr.strip()
                if "-600" in err_msg:
                    # Application isn't running; launch it in background and retry once
                    subprocess.run(["/usr/bin/open", "-g", "-a", "Calendar"], capture_output=True, check=False)
                    import time
                    time.sleep(1.5)
                    res = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=10.0)
                    if res.returncode == 0:
                        return res.stdout.strip()
                    err_msg = res.stderr.strip()

                if "-1743" in err_msg:
                    raise PermissionError(
                        "macOS Calendar permission denied. Please grant Calendar access to Terminal in "
                        "System Settings -> Privacy & Security -> Calendars / Automation."
                    )
                raise RuntimeError(f"Calendar AppleScript error ({res.returncode}): {err_msg}")
            return res.stdout.strip()
        except subprocess.TimeoutExpired:
            raise TimeoutError("Calendar AppleScript command timed out after 10.0 seconds.")

    async def list_calendars(self) -> List[str]:
        """List available local and synced calendars."""
        if self._mock_mode:
            return list(self._mock_calendars)

        script = 'tell application "Calendar" to get name of every calendar'
        out = self._run_osascript(script)
        if not out:
            return []
        return [c.strip() for c in out.split(",") if c.strip()]

    async def search_events(self, params: Dict[str, Any]) -> List[Dict[str, Any]]:
        """Search calendar events by summary substring or booking reference."""
        query = str(params.get("query", "")).strip().lower()
        booking_ref = str(params.get("booking_ref", "")).strip()

        if self._mock_mode:
            matches = []
            for ev in self._mock_events.values():
                title_match = not query or query in ev.get("title", "").lower()
                desc_match = not query or query in ev.get("description", "").lower()
                ref_match = not booking_ref or booking_ref in ev.get("description", "")
                if (title_match or desc_match) and ref_match:
                    matches.append(ev)
            return matches

        # JXA Search script with argv parameters scoped to target calendar
        jxa_script = """function run(argv) {
            var query = (argv[0] || "").toLowerCase();
            var bookingRef = argv[1] || "";
            var calName = argv[2] || "Calendar";
            var calApp = Application("Calendar");
            var results = [];
            var targetCals = calApp.calendars.whose({name: calName});
            var cal = targetCals.length > 0 ? targetCals[0] : (calApp.calendars.whose({name: "Calendar"}).length > 0 ? calApp.calendars.whose({name: "Calendar"})[0] : (calApp.calendars.length > 0 ? calApp.calendars[0] : null));
            if (cal) {
                var evts = cal.events();
                var startIdx = Math.max(0, evts.length - 100);
                for (var j = evts.length - 1; j >= startIdx; j--) {
                    var e = evts[j];
                    var title = (e.summary() || "");
                    var desc = (e.description() || "");
                    var loc = (e.location() || "");
                    var matchTitle = !query || title.toLowerCase().indexOf(query) !== -1;
                    var matchDesc = !query || desc.toLowerCase().indexOf(query) !== -1;
                    var matchRef = !bookingRef || desc.indexOf(bookingRef) !== -1 || title.indexOf(bookingRef) !== -1;
                    if ((matchTitle || matchDesc) && matchRef) {
                        results.push({
                            id: e.id(),
                            title: title,
                            location: loc,
                            description: desc,
                            start_iso: e.startDate() ? e.startDate().toISOString() : null,
                            end_iso: e.endDate() ? e.endDate().toISOString() : null,
                            calendar: cal.name()
                        });
                        if (results.length >= 10) break;
                    }
                }
            }
            return JSON.stringify(results);
        }"""
        cmd = ["/usr/bin/osascript", "-l", "JavaScript", "-e", jxa_script, query, booking_ref, params.get("calendar_name", "Calendar")]
        res = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=10.0)
        if res.returncode == 0 and res.stdout.strip():
            try:
                return json.loads(res.stdout.strip())
            except Exception:
                pass
        return []

    async def read_event(self, params: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Read detailed event metadata by ID or booking reference."""
        event_id = params.get("event_id")
        booking_ref = params.get("booking_ref")

        if self._mock_mode:
            if event_id and event_id in self._mock_events:
                return self._mock_events[event_id]
            if booking_ref:
                for ev in self._mock_events.values():
                    if booking_ref in ev.get("description", ""):
                        return ev
            return None

        events = await self.search_events({"query": "", "booking_ref": booking_ref or ""})
        if event_id:
            for ev in events:
                if ev.get("id") == event_id:
                    return ev
            return None
        return events[0] if events else None

    async def create_event(self, params: Dict[str, Any]) -> Dict[str, Any]:
        """Create a new calendar event, or update existing event if booking reference matches (duplicate prevention)."""
        title = params.get("title")
        if not title:
            raise ValueError("Parameter 'title' is required.")
        start_iso = params.get("start_iso")
        end_iso = params.get("end_iso")
        location = params.get("location", "")
        description = params.get("description") or params.get("notes", "")
        calendar_name = params.get("calendar_name", "Calendar")
        booking_ref = params.get("booking_ref", "")

        # Duplicate check: check if event with this booking_ref already exists
        if booking_ref:
            existing = await self.read_event({"booking_ref": booking_ref})
            if existing:
                logger.info(f"Existing event found for booking ref {booking_ref}. Updating instead of duplicating.")
                return await self.update_event({
                    "event_id": existing["id"],
                    "title": title,
                    "start_iso": start_iso,
                    "end_iso": end_iso,
                    "location": location,
                    "description": description,
                })

        if self._mock_mode:
            evt_id = f"mock-cal-{uuid.uuid4().hex[:8]}"
            evt_data = {
                "id": evt_id,
                "title": title,
                "start_iso": start_iso,
                "end_iso": end_iso,
                "location": location,
                "description": description,
                "calendar": calendar_name,
                "created_at": datetime.utcnow().isoformat(),
            }
            self._mock_events[evt_id] = evt_data
            return {
                "status": "created",
                "event_id": evt_id,
                "title": title,
                "calendar": calendar_name,
                "action": "create_event",
            }

        # Native JXA event creation with parsed start_iso / end_iso
        jxa_create = """function run(argv) {
            var title = argv[0];
            var location = argv[1] || "";
            var description = argv[2] || "";
            var calName = argv[3] || "Calendar";
            var startIso = argv[4] || "";
            var endIso = argv[5] || "";
            var calApp = Application("Calendar");
            var targetCals = calApp.calendars.whose({name: calName});
            var targetCal = targetCals.length > 0 ? targetCals[0] : (calApp.calendars.whose({name: "Calendar"}).length > 0 ? calApp.calendars.whose({name: "Calendar"})[0] : calApp.calendars[0]);
            var startDate = startIso ? new Date(startIso) : new Date(Date.now() + 7200 * 1000);
            var endDate = endIso ? new Date(endIso) : new Date(startDate.getTime() + 7200 * 1000);
            var newEvt = calApp.Event({
                summary: title,
                startDate: startDate,
                endDate: endDate,
                location: location,
                description: description
            });
            targetCal.events.push(newEvt);
            return newEvt.uid();
        }"""
        cmd = [
            "/usr/bin/osascript", "-l", "JavaScript", "-e", jxa_create,
            title, location, description, calendar_name,
            str(start_iso or ""), str(end_iso or ""),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=10.0)
        if res.returncode != 0:
            err_msg = res.stderr.strip()
            if "-1743" in err_msg:
                raise PermissionError(
                    "macOS Calendar permission denied. Please grant Calendar access in System Settings -> Privacy & Security -> Calendars."
                )
            raise RuntimeError(f"Calendar JXA error ({res.returncode}): {err_msg}")
        evt_uid = res.stdout.strip()
        return {
            "status": "created",
            "event_id": evt_uid,
            "title": title,
            "calendar": calendar_name,
            "start_iso": start_iso,
            "end_iso": end_iso,
            "action": "create_event",
        }

    async def update_event(self, params: Dict[str, Any]) -> Dict[str, Any]:
        """Update an existing calendar event."""
        event_id = params.get("event_id")
        if not event_id:
            raise ValueError("Parameter 'event_id' is required for update.")

        if self._mock_mode:
            if event_id not in self._mock_events:
                raise FileNotFoundError(f"Calendar event '{event_id}' not found.")
            ev = self._mock_events[event_id]
            for field in ["title", "location", "description", "start_iso", "end_iso"]:
                if field in params and params[field] is not None:
                    ev[field] = params[field]
            return {"status": "updated", "event_id": event_id, "action": "update_event"}

        # Native JXA update supporting summary, location, description, startDate, and endDate
        jxa_update = """function run(argv) {
            var targetUid = argv[0];
            var newSummary = argv[1] || "";
            var newLoc = argv[2] || "";
            var newDesc = argv[3] || "";
            var newStartIso = argv[4] || "";
            var newEndIso = argv[5] || "";
            var preferredCal = argv[6] || "Calendar";
            var calApp = Application("Calendar");
            var cals = calApp.calendars.whose({writable: true})();
            var ordered = [];
            for (var i = 0; i < cals.length; i++) {
                try {
                    if (cals[i].name() === preferredCal) {
                        ordered.unshift(cals[i]);
                    } else {
                        ordered.push(cals[i]);
                    }
                } catch (e) {
                    ordered.push(cals[i]);
                }
            }
            for (var i = 0; i < ordered.length; i++) {
                try {
                    var evts = ordered[i].events.whose({uid: targetUid})();
                    if (evts.length > 0) {
                        var ev = evts[0];
                        if (newSummary) ev.summary = newSummary;
                        if (newLoc) ev.location = newLoc;
                        if (newDesc) ev.description = newDesc;
                        if (newStartIso) ev.startDate = new Date(newStartIso);
                        if (newEndIso) ev.endDate = new Date(newEndIso);
                        return targetUid;
                    }
                } catch (e) {}
            }
            return "";
        }"""
        cmd = [
            "/usr/bin/osascript", "-l", "JavaScript", "-e", jxa_update,
            event_id,
            params.get("title") or "",
            params.get("location") or "",
            params.get("description") or params.get("notes") or "",
            str(params.get("start_iso") or ""),
            str(params.get("end_iso") or ""),
            str(params.get("calendar_name") or "Calendar"),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=25.0)
        if res.returncode != 0:
            err_msg = res.stderr.strip()
            if "-1743" in err_msg:
                raise PermissionError(
                    "macOS Calendar permission denied. Please grant Calendar access in System Settings -> Privacy & Security -> Calendars."
                )
            raise RuntimeError(f"Calendar JXA update error ({res.returncode}): {err_msg}")
        if not res.stdout.strip():
            raise FileNotFoundError(f"Calendar event '{event_id}' not found in Apple Calendar.")
        return {"status": "updated", "event_id": event_id, "action": "update_event"}

    async def delete_event(self, params: Dict[str, Any]) -> Dict[str, Any]:
        """Delete an event. Explicit confirmation parameter required."""
        event_id = params.get("event_id")
        confirm = params.get("confirm", False)
        if not confirm:
            raise PermissionError("Explicit confirmation (confirm=True) required to delete calendar events.")
        if not event_id:
            raise ValueError("Parameter 'event_id' is required for delete.")

        if self._mock_mode:
            if event_id in self._mock_events:
                del self._mock_events[event_id]
                return {"status": "deleted", "event_id": event_id}
            raise FileNotFoundError(f"Calendar event '{event_id}' not found.")

        jxa_delete = """function run(argv) {
            var targetUid = argv[0];
            var preferredCal = argv[1] || "Calendar";
            var calApp = Application("Calendar");
            var cals = calApp.calendars.whose({writable: true})();
            var ordered = [];
            for (var i = 0; i < cals.length; i++) {
                try {
                    if (cals[i].name() === preferredCal) {
                        ordered.unshift(cals[i]);
                    } else {
                        ordered.push(cals[i]);
                    }
                } catch (e) {
                    ordered.push(cals[i]);
                }
            }
            for (var i = 0; i < ordered.length; i++) {
                try {
                    var evts = ordered[i].events.whose({uid: targetUid})();
                    if (evts.length > 0) {
                        calApp.delete(evts[0]);
                        return targetUid;
                    }
                } catch (e) {}
            }
            return "";
        }"""
        cmd = [
            "/usr/bin/osascript", "-l", "JavaScript", "-e", jxa_delete,
            event_id,
            str(params.get("calendar_name") or "Calendar"),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=25.0)
        if res.returncode != 0:
            err_msg = res.stderr.strip()
            if "-1743" in err_msg:
                raise PermissionError(
                    "macOS Calendar permission denied. Please grant Calendar access in System Settings -> Privacy & Security -> Calendars."
                )
            raise RuntimeError(f"Calendar JXA delete error ({res.returncode}): {err_msg}")
        if not res.stdout.strip():
            raise FileNotFoundError(f"Calendar event '{event_id}' not found in Apple Calendar.")
        return {"status": "deleted", "event_id": event_id}

    async def check_conflicts(self, params: Dict[str, Any]) -> Dict[str, Any]:
        """Detect overlapping calendar events in the requested [start_iso, end_iso] window."""
        start_iso = params.get("start_iso")
        end_iso = params.get("end_iso")
        if not start_iso or not end_iso:
            return {"has_conflict": False, "conflicts": []}

        target_start = datetime.fromisoformat(str(start_iso).replace("Z", "+00:00"))
        target_end = datetime.fromisoformat(str(end_iso).replace("Z", "+00:00"))
        if target_start.tzinfo is None:
            from datetime import timezone as _tz
            target_start = target_start.replace(tzinfo=_tz.utc)
        if target_end.tzinfo is None:
            from datetime import timezone as _tz
            target_end = target_end.replace(tzinfo=_tz.utc)

        candidates = await self.search_events({"query": ""})
        conflicts: List[Dict[str, Any]] = []
        for ev in candidates:
            ev_s_raw = ev.get("start_iso")
            ev_e_raw = ev.get("end_iso")
            if not ev_s_raw or not ev_e_raw:
                continue
            try:
                ev_s = datetime.fromisoformat(str(ev_s_raw).replace("Z", "+00:00"))
                ev_e = datetime.fromisoformat(str(ev_e_raw).replace("Z", "+00:00"))
                if ev_s.tzinfo is None:
                    from datetime import timezone as _tz
                    ev_s = ev_s.replace(tzinfo=_tz.utc)
                if ev_e.tzinfo is None:
                    from datetime import timezone as _tz
                    ev_e = ev_e.replace(tzinfo=_tz.utc)
                if ev_s < target_end and ev_e > target_start:
                    conflicts.append(
                        {
                            "event_id": ev.get("id"),
                            "title": ev.get("title"),
                            "start_iso": ev_s_raw,
                            "end_iso": ev_e_raw,
                        }
                    )
            except Exception:
                continue
        return {"has_conflict": len(conflicts) > 0, "conflicts": conflicts}
