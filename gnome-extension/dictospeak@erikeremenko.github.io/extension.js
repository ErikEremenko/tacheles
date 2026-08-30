/* dictospeak — top-bar dictation indicator for GNOME Shell.
 *
 * Why this exists: GNOME auto-hides notification banners after a few seconds regardless of the
 * expire-timeout hint, so a notification cannot tell you that a recording is still running. A
 * panel button can, and it is also somewhere to put the transcripts — the clipboard is owned by
 * a wl-copy child process that dies with the session, so a transcript can be on the clipboard
 * one moment and gone the next. Here they persist, and any of them is one click from being
 * copied again.
 *
 * The extension holds no state of its own. It reads the same two files the CLI writes:
 *   $XDG_RUNTIME_DIR/dictospeak/state.json   the state machine
 *   ~/.local/share/dictospeak/history.jsonl  past transcripts
 */

import GObject from 'gi://GObject';
import St from 'gi://St';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import Clutter from 'gi://Clutter';

import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';
import * as PanelMenu from 'resource:///org/gnome/shell/ui/panelMenu.js';
import * as PopupMenu from 'resource:///org/gnome/shell/ui/popupMenu.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';

const HISTORY_ITEMS = 8;
const SNIPPET_CHARS = 64;
/* How long the green tick lingers after a transcript lands. */
const READY_LINGER_MS = 6000;

const ICONS = {
    idle: 'audio-input-microphone-symbolic',
    recording: 'media-record-symbolic',
    transcribing: 'content-loading-symbolic',
    ready: 'object-select-symbolic',
};

function runtimeDir() {
    const base = GLib.getenv('XDG_RUNTIME_DIR') || `/tmp/dictospeak-${GLib.get_user_name()}`;
    return GLib.build_filenamev([base, 'dictospeak']);
}

function historyPath() {
    const base = GLib.getenv('XDG_DATA_HOME') ||
        GLib.build_filenamev([GLib.get_home_dir(), '.local', 'share']);
    return GLib.build_filenamev([base, 'dictospeak', 'history.jsonl']);
}

/* The CLI lives in a private virtualenv, so an absolute path is the reliable one; PATH is not
 * guaranteed to contain it in the shell's environment. */
function cliPath() {
    const candidates = [
        GLib.build_filenamev([GLib.get_home_dir(), '.local/share/dictospeak/venv/bin/dictospeak']),
        GLib.build_filenamev([GLib.get_home_dir(), '.local/bin/dictospeak']),
    ];
    for (const c of candidates) {
        if (GLib.file_test(c, GLib.FileTest.IS_EXECUTABLE))
            return c;
    }
    return GLib.find_program_in_path('dictospeak');
}

function readFile(path) {
    try {
        const [ok, bytes] = GLib.file_get_contents(path);
        if (!ok)
            return null;
        return new TextDecoder('utf-8').decode(bytes);
    } catch {
        return null;
    }
}

function readState() {
    const raw = readFile(GLib.build_filenamev([runtimeDir(), 'state.json']));
    if (!raw)
        return {state: 'idle'};
    try {
        const d = JSON.parse(raw);
        return {
            state: d.state || 'idle',
            profile: d.profile || '',
            startedAt: Number(d.started_at) || 0,
        };
    } catch {
        return {state: 'idle'};
    }
}

/* Only the tail of history.jsonl is needed, but the file is capped at a few thousand lines by
 * the CLI, so reading it whole stays cheap and avoids a partial-line parse. */
function readHistory(limit) {
    const raw = readFile(historyPath());
    if (!raw)
        return [];
    const out = [];
    const lines = raw.split('\n').filter(l => l.trim());
    for (let i = lines.length - 1; i >= 0 && out.length < limit; i--) {
        try {
            const d = JSON.parse(lines[i]);
            if (d && d.text)
                out.push(d);
        } catch {
            /* a truncated final line is normal while the CLI is writing */
        }
    }
    return out;
}

function snippet(text, n = SNIPPET_CHARS) {
    const flat = text.replace(/\s+/g, ' ').trim();
    return flat.length <= n ? flat : `${flat.slice(0, n - 1)}…`;
}

function clockTime(ts) {
    const dt = GLib.DateTime.new_from_unix_local(Math.floor(ts));
    return dt ? dt.format('%H:%M') : '';
}

const Indicator = GObject.registerClass(
class Indicator extends PanelMenu.Button {
    _init(ext) {
        super._init(0.5, 'dictospeak', false);
        this._ext = ext;
        this._state = 'idle';
        this._startedAt = 0;
        this._tickId = 0;
        this._readyId = 0;

        const box = new St.BoxLayout({style_class: 'panel-status-menu-box dictospeak-indicator'});
        this._icon = new St.Icon({
            icon_name: ICONS.idle,
            style_class: 'system-status-icon',
        });
        this._timer = new St.Label({
            text: '',
            y_align: Clutter.ActorAlign.CENTER,
            style_class: 'dictospeak-timer',
            visible: false,
        });
        box.add_child(this._icon);
        box.add_child(this._timer);
        this.add_child(box);

        this._statusItem = new PopupMenu.PopupMenuItem('', {reactive: false});
        this.menu.addMenuItem(this._statusItem);
        this.menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());

        this._historySection = new PopupMenu.PopupMenuSection();
        this.menu.addMenuItem(this._historySection);
        this.menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());

        this._actionItem = new PopupMenu.PopupMenuItem('Start dictation');
        this._actionItem.connect('activate', () => this._primaryAction());
        this.menu.addMenuItem(this._actionItem);

        this._cancelItem = new PopupMenu.PopupMenuItem('Cancel recording');
        this._cancelItem.connect('activate', () => this._spawn(['cancel']));
        this.menu.addMenuItem(this._cancelItem);

        /* Rebuilding the transcript list on open keeps it correct without polling the file. */
        this.menu.connect('open-state-changed', (_m, open) => {
            if (open)
                this._buildHistory();
        });

        this.connect('button-press-event', (_a, event) => {
            /* Middle click copies the newest transcript without opening the menu — the fastest
             * possible recovery when a paste did not land. */
            if (event.get_button() === Clutter.BUTTON_MIDDLE) {
                this._copyLatest();
                return Clutter.EVENT_STOP;
            }
            return Clutter.EVENT_PROPAGATE;
        });

        this._applyState(readState());
    }

    _spawn(args) {
        const cli = cliPath();
        if (!cli) {
            Main.notify('dictospeak', 'Could not find the dictospeak command.');
            return;
        }
        try {
            const proc = Gio.Subprocess.new([cli, ...args], Gio.SubprocessFlags.NONE);
            proc.wait_async(null, null);
        } catch (e) {
            Main.notify('dictospeak', `Could not run dictospeak: ${e.message}`);
        }
    }

    _primaryAction() {
        this._spawn(['toggle']);
    }

    _copy(text, label) {
        St.Clipboard.get_default().set_text(St.ClipboardType.CLIPBOARD, text);
        St.Clipboard.get_default().set_text(St.ClipboardType.PRIMARY, text);
        Main.notify('dictospeak', label || 'Copied to clipboard');
    }

    _copyLatest() {
        const rows = readHistory(1);
        if (!rows.length) {
            Main.notify('dictospeak', 'No transcripts yet.');
            return;
        }
        this._copy(rows[0].text, `Copied: ${snippet(rows[0].text, 40)}`);
    }

    _buildHistory() {
        this._historySection.removeAll();
        const rows = readHistory(HISTORY_ITEMS);
        if (!rows.length) {
            const empty = new PopupMenu.PopupMenuItem('No transcripts yet', {reactive: false});
            empty.label.add_style_class_name('dictospeak-history-empty');
            this._historySection.addMenuItem(empty);
            return;
        }
        for (const row of rows) {
            const label = `${clockTime(row.ts)}  ${snippet(row.text)}`;
            const item = new PopupMenu.PopupMenuItem(label);
            item.label.add_style_class_name('dictospeak-history-item');
            item.connect('activate', () => this._copy(row.text));
            this._historySection.addMenuItem(item);
        }
    }

    _setIcon(name, styleClass) {
        this._icon.icon_name = name;
        for (const c of ['dictospeak-icon-recording', 'dictospeak-icon-transcribing',
            'dictospeak-icon-ready'])
            this._icon.remove_style_class_name(c);
        if (styleClass)
            this._icon.add_style_class_name(styleClass);
    }

    _stopTicking() {
        if (this._tickId) {
            GLib.source_remove(this._tickId);
            this._tickId = 0;
        }
        this._timer.visible = false;
        this._timer.remove_style_class_name('dictospeak-timer-recording');
    }

    _startTicking() {
        this._timer.visible = true;
        this._timer.add_style_class_name('dictospeak-timer-recording');
        const tick = () => {
            const secs = Math.max(0, Math.floor(Date.now() / 1000 - this._startedAt));
            const m = Math.floor(secs / 60);
            const s = secs % 60;
            this._timer.text = `${m}:${s.toString().padStart(2, '0')}`;
            return GLib.SOURCE_CONTINUE;
        };
        tick();
        this._tickId = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, 1, tick);
    }

    _clearReady() {
        if (this._readyId) {
            GLib.source_remove(this._readyId);
            this._readyId = 0;
        }
    }

    _applyState(st) {
        const prev = this._state;
        this._state = st.state;
        this._startedAt = st.startedAt || 0;
        this._clearReady();

        if (st.state === 'recording') {
            this._setIcon(ICONS.recording, 'dictospeak-icon-recording');
            this._statusItem.label.text =
                `Recording${st.profile ? ` · ${st.profile}` : ''}`;
            this._actionItem.label.text = 'Stop and transcribe';
            this._cancelItem.visible = true;
            this._startTicking();
            return;
        }

        this._stopTicking();

        if (st.state === 'transcribing') {
            this._setIcon(ICONS.transcribing, 'dictospeak-icon-transcribing');
            this._statusItem.label.text = 'Transcribing…';
            this._actionItem.label.text = 'Start dictation';
            this._cancelItem.visible = false;
            return;
        }

        /* Idle. Coming out of transcribing means a transcript just landed, which is worth
         * showing for a few seconds — it is the confirmation that the text is ready. */
        this._cancelItem.visible = false;
        this._actionItem.label.text = 'Start dictation';
        if (prev === 'transcribing') {
            this._setIcon(ICONS.ready, 'dictospeak-icon-ready');
            const rows = readHistory(1);
            this._statusItem.label.text = rows.length
                ? `Ready · ${snippet(rows[0].text, 40)}`
                : 'Ready';
            this._readyId = GLib.timeout_add(GLib.PRIORITY_DEFAULT, READY_LINGER_MS, () => {
                this._setIcon(ICONS.idle, null);
                this._statusItem.label.text = 'Idle';
                this._readyId = 0;
                return GLib.SOURCE_REMOVE;
            });
            return;
        }
        this._setIcon(ICONS.idle, null);
        this._statusItem.label.text = 'Idle';
    }

    refresh() {
        this._applyState(readState());
    }

    destroy() {
        this._stopTicking();
        this._clearReady();
        super.destroy();
    }
});

export default class DictospeakExtension extends Extension {
    enable() {
        this._indicator = new Indicator(this);
        Main.panel.addToStatusArea(this.uuid, this._indicator);

        /* Watch the runtime directory rather than state.json itself: the CLI writes the state
         * atomically via rename, which replaces the inode and would break a file monitor. */
        const dir = Gio.File.new_for_path(runtimeDir());
        try {
            if (!dir.query_exists(null))
                dir.make_directory_with_parents(null);
        } catch {
            /* another process may have created it in between */
        }
        try {
            this._monitor = dir.monitor_directory(Gio.FileMonitorFlags.WATCH_MOVES, null);
            this._monitor.connect('changed', (_m, file) => {
                if (file && file.get_basename() === 'state.json')
                    this._indicator?.refresh();
            });
        } catch {
            this._monitor = null;
        }

        /* A slow safety net in case the monitor misses an event (or could not be created). */
        this._pollId = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, 3, () => {
            this._indicator?.refresh();
            return GLib.SOURCE_CONTINUE;
        });
    }

    disable() {
        if (this._pollId) {
            GLib.source_remove(this._pollId);
            this._pollId = 0;
        }
        this._monitor?.cancel();
        this._monitor = null;
        this._indicator?.destroy();
        this._indicator = null;
    }
}
