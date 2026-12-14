"""MacOS Notes Adapter for STAGE Local Daemon.
Integrates with Apple Notes via native osascript (AppleScript/JXA).
Supports searching, reading, creating, updating, and deleting notes.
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

logger = logging.getLogger("macos_notes_adapter")


class MacOSNotesAdapter(BaseDeviceAdapter):
    """Adapter for Apple Notes operations on macOS."""

    def __init__(self, mock_mode: bool = False):
        self._mock_mode = mock_mode or (sys.platform != "darwin")
        self._mock_notes: Dict[str, Dict[str, Any]] = {}

    @property
    def name(self) -> str:
        return "notes"

    @property
    def is_read_only(self) -> bool:
        return False

    async def status(self) -> Dict[str, Any]:
        return {
            "adapter": "notes",
            "supported": True,
            "mock_mode": self._mock_mode,
        }

    async def search(self, params: Dict[str, Any]) -> Dict[str, Any]:
        results = await self.search_notes(params)
        return {"adapter": "notes", "count": len(results), "notes": results}

    async def read(self, params: Dict[str, Any]) -> Dict[str, Any]:
        note = await self.read_note(params)
        return {"adapter": "notes", "note": note}

    def _run_osascript(self, script: str, args: List[str] = None) -> str:
        """Execute parameterized osascript safely via subprocess without shell interpolation."""
        cmd = ["/usr/bin/osascript", "-e", script]
        if args:
            cmd.extend([str(a) for a in args])
        try:
            res = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=10.0)
            if res.returncode != 0:
                err_msg = res.stderr.strip()
                if "-1743" in err_msg:
                    raise PermissionError(
                        "macOS Notes permission denied. Please grant Notes access to Terminal in "
                        "System Settings -> Privacy & Security -> Automation."
                    )
                raise RuntimeError(f"Notes AppleScript error ({res.returncode}): {err_msg}")
            return res.stdout.strip()
        except subprocess.TimeoutExpired:
            raise TimeoutError("Notes AppleScript command timed out after 10.0 seconds.")

    async def search_notes(self, params: Dict[str, Any]) -> List[Dict[str, Any]]:
        """Search notes by title/body substring or booking reference."""
        query = str(params.get("query", "")).strip().lower()
        booking_ref = str(params.get("booking_ref", "")).strip()

        if self._mock_mode:
            matches = []
            for n in self._mock_notes.values():
                name_match = not query or query in n.get("name", "").lower()
                body_match = not query or query in n.get("body", "").lower()
                ref_match = not booking_ref or booking_ref in n.get("body", "") or booking_ref in n.get("name", "")
                if (name_match or body_match) and ref_match:
                    matches.append(n)
            return matches

        jxa_search = """function run(argv) {
            var query = (argv[0] || "").toLowerCase();
            var bookingRef = argv[1] || "";
            var notesApp = Application("Notes");
            var results = [];
            var seen = {};
            if (bookingRef) {
                var byRef = notesApp.notes.whose({body: {_contains: bookingRef}})();
                for (var i = 0; i < byRef.length && results.length < 20; i++) {
                    var n = byRef[i];
                    var folderName = "Notes";
                    try { folderName = n.container().name(); } catch (e) {}
                    if (folderName === "Recently Deleted") continue;
                    var nid = n.id();
                    var name = n.name() || "";
                    var body = n.body() || "";
                    if (!query || name.toLowerCase().indexOf(query) !== -1 || body.toLowerCase().indexOf(query) !== -1) {
                        seen[nid] = true;
                        results.push({
                            id: nid,
                            name: name,
                            body_preview: body.substring(0, 300),
                            folder: folderName,
                            modified_at: null
                        });
                    }
                }
            }
            var ids = notesApp.notes.id();
            var names = notesApp.notes.name();
            for (var i = 0; i < ids.length && results.length < 20; i++) {
                if (seen[ids[i]]) continue;
                var name = names[i] || "";
                var matchName = !query || name.toLowerCase().indexOf(query) !== -1;
                var matchRef = !bookingRef || name.indexOf(bookingRef) !== -1;
                if (matchName && matchRef) {
                    var bodyPreview = "";
                    try {
                        bodyPreview = (notesApp.notes.whose({id: ids[i]})()[0].body() || "").substring(0, 300);
                    } catch (e) {}
                    results.push({
                        id: ids[i],
                        name: name,
                        body_preview: bodyPreview,
                        folder: "Notes",
                        modified_at: null
                    });
                }
            }
            return JSON.stringify(results);
        }"""
        cmd = ["/usr/bin/osascript", "-l", "JavaScript", "-e", jxa_search, query, booking_ref]
        res = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=15.0)
        if res.returncode != 0:
            err_msg = res.stderr.strip()
            if "-1743" in err_msg:
                raise PermissionError(
                    "macOS Notes permission denied. Please grant Notes access in System Settings -> Privacy & Security -> Automation."
                )
            raise RuntimeError(f"Notes JXA search error ({res.returncode}): {err_msg}")
        if res.stdout.strip():
            try:
                return json.loads(res.stdout.strip())
            except Exception:
                pass
        return []

    async def read_note(self, params: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Read full note body by ID or booking reference."""
        note_id = params.get("note_id")
        booking_ref = params.get("booking_ref") or params.get("booking_code")

        if self._mock_mode:
            if note_id and note_id in self._mock_notes:
                return self._mock_notes[note_id]
            if note_id:
                return None
            if booking_ref:
                for n in self._mock_notes.values():
                    if booking_ref in n.get("body", "") or booking_ref in n.get("name", ""):
                        return n
            return None

        jxa_read = """function run(argv) {
            var noteId = argv[0] || "";
            var bookingRef = argv[1] || "";
            var notesApp = Application("Notes");
            if (noteId) {
                var byId = notesApp.notes.whose({id: noteId})();
                if (byId.length > 0) {
                    var n = byId[0];
                    var folderName = "Notes";
                    try { folderName = n.container().name(); } catch (e) {}
                    if (folderName === "Recently Deleted") return "null";
                    return JSON.stringify({id: n.id(), name: n.name(), body: n.body(), folder: folderName});
                }
                return "null";
            }
            if (bookingRef) {
                var ids = notesApp.notes.id();
                var names = notesApp.notes.name();
                for (var i = 0; i < ids.length; i++) {
                    var name = names[i] || "";
                    if (name.indexOf(bookingRef) !== -1) {
                        var m = notesApp.notes.whose({id: ids[i]})()[0];
                        var mFolder = "Notes";
                        try { mFolder = m.container().name(); } catch (e) {}
                        if (mFolder === "Recently Deleted") continue;
                        return JSON.stringify({id: m.id(), name: m.name(), body: m.body(), folder: mFolder});
                    }
                }
                var byRef = notesApp.notes.whose({body: {_contains: bookingRef}})();
                for (var j = 0; j < byRef.length; j++) {
                    var n = byRef[j];
                    var nFolder = "Notes";
                    try { nFolder = n.container().name(); } catch (e) {}
                    if (nFolder === "Recently Deleted") continue;
                    return JSON.stringify({id: n.id(), name: n.name(), body: n.body(), folder: nFolder});
                }
            }
            return "null";
        }"""
        cmd = ["/usr/bin/osascript", "-l", "JavaScript", "-e", jxa_read, note_id or "", booking_ref or ""]
        res = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=15.0)
        if res.returncode != 0:
            err_msg = res.stderr.strip()
            if "-1743" in err_msg:
                raise PermissionError(
                    "macOS Notes permission denied. Please grant Notes access in System Settings -> Privacy & Security -> Automation."
                )
            raise RuntimeError(f"Notes JXA read error ({res.returncode}): {err_msg}")
        if res.stdout.strip() and res.stdout.strip() != "null":
            try:
                return json.loads(res.stdout.strip())
            except Exception:
                pass
        return None

    async def create_note(self, params: Dict[str, Any]) -> Dict[str, Any]:
        """Create a new note or update existing if booking reference matches (duplicate prevention)."""
        name = params.get("name") or params.get("title")
        if not name:
            raise ValueError("Parameter 'name' (note title) is required.")
        body = params.get("body", "")
        folder_name = params.get("folder", "Notes")
        booking_ref = params.get("booking_ref") or params.get("booking_code") or ""

        # Duplicate check
        if booking_ref:
            existing = await self.read_note({"booking_ref": booking_ref})
            if existing:
                logger.info(f"Existing note found for booking ref {booking_ref}. Updating instead of duplicating.")
                return await self.update_note({
                    "note_id": existing["id"],
                    "name": name,
                    "body": body,
                })

        if self._mock_mode:
            note_id = f"mock-note-{uuid.uuid4().hex[:8]}"
            note_data = {
                "id": note_id,
                "name": name,
                "body": body,
                "folder": folder_name,
                "created_at": datetime.utcnow().isoformat(),
            }
            self._mock_notes[note_id] = note_data
            return {
                "status": "created",
                "note_id": note_id,
                "name": name,
                "folder": folder_name,
                "action": "create_note",
            }

        # Format HTML body for rich notes
        if not body.lstrip().startswith("<"):
            body_html = body.replace("\n", "<br/>\n")
            html_body = f"<div><h1>{name}</h1><p>{body_html}</p></div>"
        else:
            html_body = body

        jxa_create = """function run(argv) {
            var name = argv[0];
            var body = argv[1];
            var folderName = argv[2] || "Notes";
            var notesApp = Application("Notes");
            var targetFolder = notesApp.folders[0];
            var found = notesApp.folders.whose({name: folderName});
            if (found.length > 0) targetFolder = found[0];
            var newNote = notesApp.Note({name: name, body: body});
            targetFolder.notes.push(newNote);
            return JSON.stringify({status: "created", id: newNote.id(), name: name, folder: targetFolder.name()});
        }"""
        cmd = ["/usr/bin/osascript", "-l", "JavaScript", "-e", jxa_create, name, html_body, folder_name]
        res = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=15.0)
        if res.returncode != 0:
            err_msg = res.stderr.strip()
            if "-1743" in err_msg:
                raise PermissionError(
                    "macOS Notes permission denied. Please grant Notes access in System Settings -> Privacy & Security -> Automation."
                )
            raise RuntimeError(f"Notes JXA create error ({res.returncode}): {err_msg}")
        if res.stdout.strip():
            data = json.loads(res.stdout.strip())
            return {
                "status": "created",
                "note_id": data.get("id"),
                "name": name,
                "folder": data.get("folder"),
                "action": "create_note",
            }
        raise RuntimeError("Notes JXA create returned empty output without creating note.")

    async def update_note(self, params: Dict[str, Any]) -> Dict[str, Any]:
        """Update existing note body and title."""
        note_id = params.get("note_id")
        name = params.get("name") or params.get("title")
        body = params.get("body")
        if not note_id:
            raise ValueError("Parameter 'note_id' is required for update.")

        if self._mock_mode:
            if note_id not in self._mock_notes:
                raise FileNotFoundError(f"Note '{note_id}' not found.")
            n = self._mock_notes[note_id]
            if name:
                n["name"] = name
            if body:
                n["body"] = body
            return {"status": "updated", "note_id": note_id, "action": "update_note"}

        html_body = ""
        if body:
            if not body.lstrip().startswith("<"):
                body_html = body.replace("\n", "<br/>\n")
                heading = f"<h1>{name}</h1>" if name else ""
                html_body = f"<div>{heading}<p>{body_html}</p></div>"
            else:
                html_body = body

        jxa_update = """function run(argv) {
            var noteId = argv[0];
            var newBody = argv[1];
            var newName = argv[2];
            var notesApp = Application("Notes");
            var byId = notesApp.notes.whose({id: noteId})();
            if (byId.length > 0) {
                var n = byId[0];
                if (newBody) n.body = newBody;
                if (newName) n.name = newName;
                return JSON.stringify({status: "updated", id: noteId});
            }
            return JSON.stringify({status: "not_found", id: noteId});
        }"""
        cmd = ["/usr/bin/osascript", "-l", "JavaScript", "-e", jxa_update, note_id, html_body, name or ""]
        res = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=15.0)
        if res.returncode != 0:
            err_msg = res.stderr.strip()
            if "-1743" in err_msg:
                raise PermissionError(
                    "macOS Notes permission denied. Please grant Notes access in System Settings -> Privacy & Security -> Automation."
                )
            raise RuntimeError(f"Notes JXA update error ({res.returncode}): {err_msg}")
        if res.stdout.strip():
            data = json.loads(res.stdout.strip())
            if data.get("status") == "not_found":
                raise FileNotFoundError(f"Note '{note_id}' not found in Apple Notes.")
        return {"status": "updated", "note_id": note_id, "action": "update_note"}

    async def delete_note(self, params: Dict[str, Any]) -> Dict[str, Any]:
        """Delete note. Explicit confirmation parameter and STAGE ownership required."""
        note_id = params.get("note_id")
        confirm = params.get("confirm", False)
        booking_ref = params.get("booking_ref") or params.get("booking_code") or ""
        if not confirm:
            raise PermissionError("Explicit confirmation (confirm=True) required to delete notes.")
        if not note_id:
            raise ValueError("Parameter 'note_id' is required for delete.")

        if self._mock_mode:
            if note_id in self._mock_notes:
                del self._mock_notes[note_id]
                return {"status": "deleted", "note_id": note_id}
            raise FileNotFoundError(f"Note '{note_id}' not found.")

        jxa_del = """function run(argv) {
            var noteId = argv[0];
            var bookingRef = argv[1] || "";
            var notesApp = Application("Notes");
            var byId = notesApp.notes.whose({id: noteId})();
            if (byId.length > 0) {
                var n = byId[0];
                var name = n.name() || "";
                var body = n.body() || "";
                var isStageOwned = (body.indexOf("STAGE-MANAGED-START") !== -1) || (body.indexOf("Managed by STAGE") !== -1) || (name.indexOf("STAGE") !== -1);
                if (bookingRef && body.indexOf(bookingRef) === -1 && name.indexOf(bookingRef) === -1) {
                    return JSON.stringify({status: "ownership_mismatch", id: noteId});
                }
                if (!isStageOwned) {
                    return JSON.stringify({status: "ownership_mismatch", id: noteId});
                }
                notesApp.delete(n);
                return JSON.stringify({status: "deleted", id: noteId});
            }
            return JSON.stringify({status: "not_found", id: noteId});
        }"""
        cmd = ["/usr/bin/osascript", "-l", "JavaScript", "-e", jxa_del, note_id, booking_ref]
        res = subprocess.run(cmd, capture_output=True, text=True, check=False, timeout=15.0)
        if res.returncode != 0:
            err_msg = res.stderr.strip()
            if "-1743" in err_msg:
                raise PermissionError(
                    "macOS Notes permission denied. Please grant Notes access in System Settings -> Privacy & Security -> Automation."
                )
            raise RuntimeError(f"Notes JXA delete error ({res.returncode}): {err_msg}")
        if res.stdout.strip():
            data = json.loads(res.stdout.strip())
            status_val = data.get("status")
            if status_val == "ownership_mismatch":
                raise PermissionError(f"Refusing to delete note '{note_id}': STAGE ownership verification failed.")
            if status_val == "not_found":
                raise FileNotFoundError(f"Note '{note_id}' not found in Apple Notes.")
        return {"status": "deleted", "note_id": note_id}
