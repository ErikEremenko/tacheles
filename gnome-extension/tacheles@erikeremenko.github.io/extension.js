/* tacheles — top-bar dictation indicator for GNOME Shell.
 *
 * Why this exists: GNOME auto-hides notification banners after a few seconds regardless of the
 * expire-timeout hint, so a notification cannot tell you that a recording is still running. A
 * panel button can, and it is also somewhere to put the transcripts — the clipboard is owned by
 * a wl-copy child process that dies with the session, so a transcript can be on the clipboard
 * one moment and gone the next. Here they persist, and any of them is one click from being
 * copied again.
 *
 * The extension holds no state of its own. It reads the same two files the CLI writes:
 *   $XDG_RUNTIME_DIR/tacheles/state.json   the state machine
 *   ~/.local/share/tacheles/history.jsonl  past transcripts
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
const RECORDING_ITEMS = 10;
/* Which application had focus when recording began. A plain process cannot ask this on
 * Wayland — only code inside the shell can — and it is what decides whether the transcript
 * should be pasted with Ctrl+V or Ctrl+Shift+V. Captured at the START of a recording, because
 * the target is the window you were typing in when you began, not whatever you clicked
 * afterwards while talking. */
const FOCUS_FILE = 'focus.json';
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
    const base = GLib.getenv('XDG_RUNTIME_DIR') || `/tmp/tacheles-${GLib.get_user_name()}`;
    return GLib.build_filenamev([base, 'tacheles']);
}

function historyPath() {
    const base = GLib.getenv('XDG_DATA_HOME') ||
        GLib.build_filenamev([GLib.get_home_dir(), '.local', 'share']);
    return GLib.build_filenamev([base, 'tacheles', 'history.jsonl']);
}

/* The CLI lives in a private virtualenv, so an absolute path is the reliable one; PATH is not
 * guaranteed to contain it in the shell's environment. */
function cliPath() {
    const candidates = [
        GLib.build_filenamev([GLib.get_home_dir(), '.local/share/tacheles/venv/bin/tacheles']),
        GLib.build_filenamev([GLib.get_home_dir(), '.local/bin/tacheles']),
    ];
    for (const c of candidates) {
        if (GLib.file_test(c, GLib.FileTest.IS_EXECUTABLE))
            return c;
    }
    return GLib.find_program_in_path('tacheles');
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

function writeFocusTarget() {
    let wmClass = '';
    let title = '';
    try {
        const win = global.display.focus_window;
        if (win) {
            wmClass = win.get_wm_class() || '';
            title = win.get_title() || '';
        }
    } catch {
        return;
    }
    const path = GLib.build_filenamev([runtimeDir(), FOCUS_FILE]);
    try {
        GLib.file_set_contents(
            path, JSON.stringify({wm_class: wmClass, title, at: Date.now() / 1000}));
    } catch {
        /* the runtime dir may not exist yet; the CLI falls back to its configured chord */
    }
}

/* The menu items come from menu.json, which scripts/generate_menu_json.py writes from
 * tacheles/menu.py. Generated rather than listed here as well: a second list is exactly what let
 * "Start dictation" exist on macOS and not on Windows, and a test fails when the two disagree.
 * If it cannot be read the menu still builds -- the items below it are the ones that matter least
 * often, and an indicator with no menu is worse than one with a short menu. */
function menuItems(extensionPath) {
    try {
        const file = Gio.File.new_for_path(GLib.build_filenamev([extensionPath, 'menu.json']));
        const [ok, bytes] = file.load_contents(null);
        if (!ok)
            return [];
        const parsed = JSON.parse(new TextDecoder().decode(bytes));
        return Array.isArray(parsed.items) ? parsed.items : [];
    } catch (e) {
        logError(e, 'tacheles: menu.json could not be read');
        return [];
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

/* Lists come from the CLI rather than being parsed here: it already resolves user profiles over
 * bundled ones, follows `inherits` chains and classifies capture devices, and duplicating any of
 * that in GJS would drift. */
function loadJson(args, fallback, callback) {
    const cli = cliPath();
    if (!cli) {
        callback(fallback);
        return;
    }
    try {
        const proc = Gio.Subprocess.new(
            [cli, ...args],
            Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_SILENCE);
        proc.communicate_utf8_async(null, null, (obj, res) => {
            try {
                const [, stdout] = obj.communicate_utf8_finish(res);
                callback(JSON.parse(stdout));
            } catch {
                callback(fallback);
            }
        });
    } catch {
        callback(fallback);
    }
}

function loadProfiles(callback) {
    loadJson(['profiles', '--json'], [], callback);
}

/* --no-probe matters: probing records half a second from every device, which is fine for
 * `tacheles mics` in a terminal but far too slow for a menu that has to appear on click. */
function loadMics(callback) {
    loadJson(['mics', '--json', '--no-probe'],
        {devices: [], configured: '', resolved: []}, callback);
}

/* Saved recordings, newest first. Every dictation's audio is kept, failed ones included, so a
 * take the microphone or the network spoiled can be transcribed again from here. */
function loadRecordings(callback) {
    loadJson(['recordings', '--json', '-n', String(RECORDING_ITEMS)], [], callback);
}

/* PipeWire descriptions repeat the audio controller's name on every device of a machine, which
 * pushes the part that actually distinguishes them off the edge of the menu. */
function micLabel(device) {
    const label = (device.label || device.name || '').replace(/^.*Audio Controller\s*/, '');
    return label || device.name;
}

const Indicator = GObject.registerClass(
class Indicator extends PanelMenu.Button {
    _init(ext) {
        super._init(0.5, 'tacheles', false);
        this._ext = ext;
        this._state = 'idle';
        this._startedAt = 0;
        this._tickId = 0;
        this._readyId = 0;

        const box = new St.BoxLayout({style_class: 'panel-status-menu-box tacheles-indicator'});
        this._icon = new St.Icon({
            icon_name: ICONS.idle,
            style_class: 'system-status-icon',
        });
        this._timer = new St.Label({
            text: '',
            y_align: Clutter.ActorAlign.CENTER,
            style_class: 'tacheles-timer',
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

        this._profileMenu = new PopupMenu.PopupSubMenuMenuItem('Profile');
        this.menu.addMenuItem(this._profileMenu);

        this._micMenu = new PopupMenu.PopupSubMenuMenuItem('Microphone');
        this.menu.addMenuItem(this._micMenu);

        this._recMenu = new PopupMenu.PopupSubMenuMenuItem('Saved recordings');
        this.menu.addMenuItem(this._recMenu);

        /* Built from the generated table, so this menu and the two tray menus offer the same
         * things. The two with their own behaviour keep it: dictation's label follows the state,
         * and Edit settings writes a default config first if there is none. */
        this._actionItem = null;
        this._cancelItem = null;
        for (const item of menuItems(this._ext.path)) {
            if (item.key === 'dictate') {
                this._actionItem = new PopupMenu.PopupMenuItem(item.label);
                this._actionItem.connect('activate', () => this._primaryAction());
                this.menu.addMenuItem(this._actionItem);
                continue;
            }
            if (item.key === 'cancel') {
                this._cancelItem = new PopupMenu.PopupMenuItem(item.label);
                this._cancelItem.connect('activate', () => this._spawn(item.command));
                this.menu.addMenuItem(this._cancelItem);
                this.menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
                continue;
            }
            if (item.key === 'settings') {
                const settings = new PopupMenu.PopupMenuItem(item.label);
                settings.connect('activate', () => this._openConfig());
                this.menu.addMenuItem(settings);
                continue;
            }
            /* recent, history, retry_failed, recordings, network: each is one CLI call. */
            if (item.key === 'recent' || item.key === 'recordings')
                continue;  /* these two already have their own submenus above */
            const entry = new PopupMenu.PopupMenuItem(item.label);
            entry.connect('activate', () => this._spawn(item.command));
            this.menu.addMenuItem(entry);
        }

        /* Rebuilding the transcript list on open keeps it correct without polling the file. */
        this.menu.connect('open-state-changed', (_m, open) => {
            if (open) {
                this._buildHistory();
                this._buildProfiles();
                this._buildMics();
                this._buildRecordings();
            }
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
            Main.notify('tacheles', 'Could not find the tacheles command.');
            return;
        }
        try {
            const proc = Gio.Subprocess.new([cli, ...args], Gio.SubprocessFlags.NONE);
            proc.wait_async(null, null);
        } catch (e) {
            Main.notify('tacheles', `Could not run tacheles: ${e.message}`);
        }
    }

    _primaryAction() {
        this._spawn(['toggle']);
    }

    _copy(text, label) {
        St.Clipboard.get_default().set_text(St.ClipboardType.CLIPBOARD, text);
        St.Clipboard.get_default().set_text(St.ClipboardType.PRIMARY, text);
        Main.notify('tacheles', label || 'Copied to clipboard');
    }

    _openConfig() {
        /* The config is a commented TOML file; the desktop's default text handler is a better
         * editor than anything worth reimplementing in a panel menu. */
        const path = GLib.build_filenamev([
            GLib.get_user_config_dir(), 'tacheles', 'config.toml']);
        try {
            Gio.AppInfo.launch_default_for_uri(`file://${path}`, null);
        } catch (e) {
            Main.notify('tacheles', `Could not open ${path}: ${e.message}`);
        }
    }

    _copyLatest() {
        const rows = readHistory(1);
        if (!rows.length) {
            Main.notify('tacheles', 'No transcripts yet.');
            return;
        }
        this._copy(rows[0].text, `Copied: ${snippet(rows[0].text, 40)}`);
    }

    _buildProfiles() {
        loadProfiles(rows => {
            this._profileMenu.menu.removeAll();
            if (!rows.length) {
                this._profileMenu.menu.addMenuItem(
                    new PopupMenu.PopupMenuItem('No profiles found', {reactive: false}));
                return;
            }
            for (const row of rows) {
                const label = row.keywords
                    ? `${row.name} · ${row.keywords} terms`
                    : row.name;
                const item = new PopupMenu.PopupMenuItem(label);
                if (row.default) {
                    item.setOrnament(PopupMenu.Ornament.DOT);
                    this._profileMenu.label.text = `Profile · ${row.name}`;
                }
                item.connect('activate', () => this._setProfile(row.name));
                this._profileMenu.menu.addMenuItem(item);
            }
        });
    }

    _buildMics() {
        loadMics(data => {
            this._micMenu.menu.removeAll();
            const inUse = (data.resolved && data.resolved[0]) || '';
            const configured = data.configured || 'builtin';

            /* The two symbolic choices come first because they are the ones that keep working
             * when hardware comes and goes: a pinned node name is stale the moment the device is
             * unplugged, whereas these are resolved again on every dictation. */
            for (const [value, label] of [['builtin', 'Built-in microphone'],
                                          ['default', 'Follow system default']]) {
                const item = new PopupMenu.PopupMenuItem(label);
                if (configured === value)
                    item.setOrnament(PopupMenu.Ornament.DOT);
                item.connect('activate', () => this._setMic(value, label));
                this._micMenu.menu.addMenuItem(item);
            }

            const devices = data.devices || [];
            if (devices.length) {
                this._micMenu.menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
                for (const device of devices) {
                    const label = micLabel(device);
                    const item = new PopupMenu.PopupMenuItem(
                        device.kind === 'bluetooth' ? `${label} (Bluetooth)` : label);
                    if (configured === device.name)
                        item.setOrnament(PopupMenu.Ornament.DOT);
                    else if (device.name === inUse)
                        item.setOrnament(PopupMenu.Ornament.CHECK);
                    item.connect('activate', () => this._setMic(device.name, label));
                    this._micMenu.menu.addMenuItem(item);
                }
            }

            this._micMenu.menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
            const test = new PopupMenu.PopupMenuItem('Test microphones…');
            test.connect('activate', () => this._testMics());
            this._micMenu.menu.addMenuItem(test);

            const current = devices.find(d => d.name === inUse);
            this._micMenu.label.text = current
                ? `Microphone · ${micLabel(current)}`
                : 'Microphone';
        });
    }

    _setMic(value, label) {
        const cli = cliPath();
        if (!cli)
            return;
        try {
            const proc = Gio.Subprocess.new([cli, 'mics', '--set', value], Gio.SubprocessFlags.NONE);
            proc.wait_async(null, () => {
                this._buildMics();
                Main.notify('tacheles', `Microphone: ${label}`);
            });
        } catch (e) {
            Main.notify('tacheles', `Could not switch microphone: ${e.message}`);
        }
    }

    /* Answers the question the menu cannot: a device that enumerates is not a device that
     * records. This actually captures from each one and reports which produced a signal. */
    _testMics() {
        Main.notify('tacheles', 'Testing microphones, speak now…');
        const cli = cliPath();
        if (!cli)
            return;
        try {
            const proc = Gio.Subprocess.new(
                [cli, 'mics'],
                Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_SILENCE);
            proc.communicate_utf8_async(null, null, (obj, res) => {
                try {
                    const [, stdout] = obj.communicate_utf8_finish(res);
                    const live = (stdout.match(/^\s+\S+\s+signal/gm) || []).length;
                    const dead = (stdout.match(/^\s+\S+\s+SILENT/gm) || []).length;
                    Main.notify('tacheles',
                        `${live} microphone(s) produced audio, ${dead} silent.`);
                } catch (e) {
                    Main.notify('tacheles', `Microphone test failed: ${e.message}`);
                }
            });
        } catch (e) {
            Main.notify('tacheles', `Microphone test failed: ${e.message}`);
        }
    }

    _setProfile(name) {
        const cli = cliPath();
        if (!cli)
            return;
        try {
            const proc = Gio.Subprocess.new([cli, 'profile', name], Gio.SubprocessFlags.NONE);
            proc.wait_async(null, () => {
                this._buildProfiles();
                Main.notify('tacheles', `Dictation profile: ${name}`);
            });
        } catch (e) {
            Main.notify('tacheles', `Could not switch profile: ${e.message}`);
        }
    }

    _buildRecordings() {
        loadRecordings(rows => {
            this._recMenu.menu.removeAll();
            const failed = rows.filter(r => r.status !== 'done' && r.status !== 'cancelled');
            this._recMenu.label.text = failed.length
                ? `Saved recordings · ${failed.length} not transcribed` : 'Saved recordings';
            if (!rows.length) {
                this._recMenu.menu.addMenuItem(
                    new PopupMenu.PopupMenuItem('None yet', {reactive: false}));
                return;
            }
            /* Clicking any row transcribes that recording again and copies the result, the same
             * as a dictation; a failed one is the usual reason to be here. */
            for (const row of rows) {
                const secs = Number(row.duration_s);
                const dur = Number.isFinite(secs) ? `${Math.round(secs)} s` : '? s';
                const status = row.status === 'done' ? 'transcribed' : (row.status || '?');
                const item = new PopupMenu.PopupMenuItem(
                    `${clockTime(row.mtime)}  ${dur}  ${status} · transcribe again`);
                item.label.add_style_class_name('tacheles-history-item');
                item.connect('activate', () => this._spawn(['retry', String(row.path)]));
                this._recMenu.menu.addMenuItem(item);
            }
            const open = new PopupMenu.PopupMenuItem('Open folder');
            open.connect('activate', () => {
                const dir = GLib.path_get_dirname(String(rows[0].path));
                try {
                    Gio.AppInfo.launch_default_for_uri(`file://${dir}`, null);
                } catch (e) {
                    Main.notify('tacheles', `Could not open ${dir}: ${e.message}`);
                }
            });
            this._recMenu.menu.addMenuItem(open);
        });
    }

    _buildHistory() {
        this._historySection.removeAll();
        const rows = readHistory(HISTORY_ITEMS);
        if (!rows.length) {
            const empty = new PopupMenu.PopupMenuItem('No transcripts yet', {reactive: false});
            empty.label.add_style_class_name('tacheles-history-empty');
            this._historySection.addMenuItem(empty);
            return;
        }
        for (const row of rows) {
            const label = `${clockTime(row.ts)}  ${snippet(row.text)}`;
            const item = new PopupMenu.PopupMenuItem(label);
            item.label.add_style_class_name('tacheles-history-item');
            item.connect('activate', () => this._copy(row.text));
            this._historySection.addMenuItem(item);
        }
    }

    _setIcon(name, styleClass) {
        this._icon.icon_name = name;
        for (const c of ['tacheles-icon-recording', 'tacheles-icon-transcribing',
            'tacheles-icon-ready'])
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
        this._timer.remove_style_class_name('tacheles-timer-recording');
    }

    _startTicking() {
        this._timer.visible = true;
        this._timer.add_style_class_name('tacheles-timer-recording');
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
            if (prev !== 'recording')
                writeFocusTarget();
            this._setIcon(ICONS.recording, 'tacheles-icon-recording');
            this._statusItem.label.text =
                `Recording${st.profile ? ` · ${st.profile}` : ''}`;
            this._actionItem.label.text = 'Stop and transcribe';
            this._cancelItem.visible = true;
            this._startTicking();
            return;
        }

        this._stopTicking();

        if (st.state === 'transcribing') {
            this._setIcon(ICONS.transcribing, 'tacheles-icon-transcribing');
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
            this._setIcon(ICONS.ready, 'tacheles-icon-ready');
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

export default class TachelesExtension extends Extension {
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
