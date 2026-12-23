"""Execute the actual local setup JavaScript with a small host/DOM double.

These tests cover message ordering and form behaviour; they do not claim to
exercise a native WebView or a physical printer. No npm packages are required.
"""

import ast
import json
from pathlib import Path
import shutil
import subprocess

import pytest


_NODE_HARNESS = r"""
const assert = require('node:assert/strict');
const vm = require('node:vm');
const payload = JSON.parse(require('node:fs').readFileSync(0, 'utf8'));

function createDialog(session = 'session-one', failType = '', fields = {}) {
  const ids = [...payload.html.matchAll(/\bid="([^"]+)"/g)].map(match => match[1]);
  const elements = {}, sent = [], timers = new Map();
  let receiver, timerId = 0, focused = '', rejectedType = failType;
  class Element {
    constructor(id = '') {
      this.id = id; this.value = ''; this.style = {}; this.children = [];
      this.attributes = {}; this.checked = false; this.disabled = false;
      this.readOnly = false; this.required = false; this.open = false;
    }
    set textContent(value) { this.text = value; this.children = []; }
    get textContent() { return this.text || ''; }
    appendChild(child) { this.children.push(child); }
    prepend(child) { this.children.unshift(child); }
    setAttribute(name, value) { this.attributes[name] = value; }
    removeAttribute(name) { delete this.attributes[name]; }
    focus() { focused = this.id; }
  }
  for (const id of ids) elements[id] = new Element(id);
  const context = {
    document: {
      getElementById(id) {
        assert.ok(elements[id], `The real dialog must contain #${id}`);
        return elements[id];
      },
      createElement: () => new Element(),
      createTextNode: text => text,
    },
    orca: {
      onMessage: fn => { receiver = fn; },
      postMessage(message) {
        if (message.type === rejectedType) throw new Error('private error details');
        sent.push(JSON.parse(JSON.stringify(message)));
      },
    },
    setTimeout(fn, delay) { const id = ++timerId; timers.set(id, {fn, delay}); return id; },
    clearTimeout: id => timers.delete(id),
    Date: {now: () => 123456789},
  };
  const action = {type: 'configure-bambu', physicalPrinterId: 11,
    materialSystemId: 21, pairingCode: 'fixture-pair-code', ...fields};
  const copy = {bambuAddressRequired: 'Address required', bambuCodeRequired: 'Code required',
    bambuMessageFailed: 'Host message failed', bambuInvalid: 'Connection failed',
    bambuSetupTimeout: 'Connection timed out', bambuNotFound: 'Nothing found'};
  const script = payload.script.replace('__ACTION__', JSON.stringify(action))
    .replace('__COPY__', JSON.stringify(copy)).replace('__SESSION__', JSON.stringify(session));
  vm.createContext(context);
  vm.runInContext(script, context);
  const d = {
    elements, sent, timers,
    input(id, value) { elements[id].value = value; elements[id].oninput?.call(elements[id]); },
    check(value) { elements['material-write'].checked = value; elements['material-write'].onchange(); },
    choose(value) { elements.candidate.value = String(value); elements.candidate.onchange(); },
    search() { elements.search.onclick(); },
    submit() { elements.form.onsubmit({preventDefault() {}}); },
    fail(type) { rejectedType = type; },
    focused: () => focused,
    last(type) { return sent.filter(message => message.type === type).at(-1); },
    receive(message) { receiver({source: 'filamenthub-host', ...message}); },
    candidates(request, fields = {}) {
      d.receive({type: 'bambu-setup-candidates', requestId: request.requestId,
        physicalPrinterId: 11, materialSystemId: 21,
        candidates: [{host: 'printer-a.local', serial: 'FIXTURE-A'}],
        discoveryAttempted: false, discoveryComplete: true, hasSavedConnection: false,
        materialWriteEnabled: false, materialWriteSerial: null, ...fields});
    },
    result(request, fields = {}) {
      d.receive({type: 'bambu-setup-result', requestId: request.requestId,
        physicalPrinterId: 11, materialSystemId: 21, ok: true, ...fields});
    },
    expire(delay) {
      for (const [id, timer] of [...timers]) {
        if (timer.delay === delay) { timers.delete(id); timer.fn(); }
      }
    },
  };
  return d;
}

eval(payload.test);
"""


@pytest.fixture(scope="module")
def run_dialog():
    node = shutil.which("node")
    if node is None:
        pytest.skip("Node is required to execute the local setup JavaScript")
    source = (Path(__file__).resolve().parents[1] / "filamenthub_plugin.py").read_text(encoding="utf-8")
    page = next(
        node.value.value
        for node in ast.parse(source).body
        if isinstance(node, ast.Assign)
        and any(isinstance(target, ast.Name) and target.id == "LOCAL_DIALOG_PAGE" for target in node.targets)
    )
    script = page.split("<script>", 1)[1].split("</script>", 1)[0]

    def run(test):
        result = subprocess.run(
            [node, "-e", _NODE_HARNESS],
            input=json.dumps({"html": page, "script": script, "test": test}),
            text=True, capture_output=True, timeout=10,
        )
        assert result.returncode == 0, result.stderr

    return run


def test_an_address_typed_on_the_page_is_not_asked_for_again(run_dialog):
    run_dialog("""
      const d = createDialog('s', '', {host: '192.168.1.42'});
      assert.equal(d.elements.host.value, '192.168.1.42');
      assert.equal(d.focused(), 'secret');
      // Another printer found in the network does not take its place.
      d.candidates(d.last('prepare-bambu-local'));
      assert.equal(d.elements.host.value, '192.168.1.42');
      assert.equal(d.elements.serial.value, '');
      // The same one brings the serial number the person did not type.
      d.search();
      d.candidates(d.last('prepare-bambu-local'), {candidates: [
        {host: '192.168.1.41', serial: 'FIXTURE-A'}, {host: '192.168.1.42', serial: 'FIXTURE-B'}]});
      assert.equal(d.elements.candidate.value, '1');
      assert.equal(d.elements.serial.value, 'FIXTURE-B');
      d.input('secret', 'fixture-access-code');
      d.submit();
      const sent = d.last('configure-bambu-local');
      assert.equal(sent.host, '192.168.1.42');
      assert.equal(sent.serial, 'FIXTURE-B');
    """)


def test_a_typed_address_is_not_followed_by_a_printer_was_not_found(run_dialog):
    run_dialog("""
      const nothing = {candidates: [], discoveryAttempted: true};
      const d = createDialog('s', '', {host: '192.168.1.42'});
      d.candidates(d.last('prepare-bambu-local'), {candidates: []});
      d.candidates(d.last('prepare-bambu-local'), nothing);
      assert.equal(d.elements.status.textContent, '');
      assert.ok(!d.elements['serial-wrap'].open);
      assert.equal(d.elements.save.disabled, false);
      // Asked for by the person, or with no address at all, the search answers.
      d.search();
      d.candidates(d.last('prepare-bambu-local'), nothing);
      assert.equal(d.elements.status.textContent, 'Nothing found');
      const empty = createDialog('t');
      empty.candidates(empty.last('prepare-bambu-local'), nothing);
      assert.equal(empty.elements.status.textContent, 'Nothing found');
    """)


@pytest.mark.parametrize("refresh", [False, True])
def test_late_search_does_not_replace_manual_address_serial_or_code(run_dialog, refresh):
    run_dialog("""
      const d = createDialog();
      if (%s) { d.candidates(d.last('prepare-bambu-local')); d.search(); }
      const request = d.last('prepare-bambu-local');
      d.input('host', 'manual-printer.local');
      d.input('serial', 'MANUAL-SERIAL');
      d.input('secret', 'fixture-access-code');
      d.candidates(request);
      assert.equal(d.elements.host.value, 'manual-printer.local');
      assert.equal(d.elements.serial.value, 'MANUAL-SERIAL');
      assert.equal(d.elements.secret.value, 'fixture-access-code');
      assert.equal(d.elements.candidate.value, '');
      assert.equal(d.elements.save.disabled, false);
    """ % json.dumps(refresh))


def test_only_the_current_search_and_binding_can_update_candidates(run_dialog):
    run_dialog("""
      const d = createDialog(), initial = d.last('prepare-bambu-local');
      d.candidates(initial); d.search();
      const refresh = d.last('prepare-bambu-local');
      d.candidates(initial, {candidates: [{host: 'stale.local'}], materialWriteEnabled: true});
      assert.equal(d.elements.host.value, 'printer-a.local');
      d.candidates(refresh, {physicalPrinterId: 99, candidates: [{host: 'foreign.local'}]});
      d.candidates(refresh, {materialSystemId: 99, candidates: [{host: 'foreign.local'}]});
      assert.equal(d.elements.host.value, 'printer-a.local');
      assert.equal(d.elements.save.disabled, true);
      d.candidates(refresh, {candidates: [{host: 'printer-b.local'}], discoveryAttempted: true});
      assert.equal(d.elements.host.value, 'printer-b.local');
      d.candidates(refresh, {candidates: [{host: 'duplicate.local'}]});
      assert.equal(d.elements.host.value, 'printer-b.local');
      assert.equal(d.elements['material-write'].checked, false);
    """)


def test_request_ids_are_distinct_in_one_clock_tick_and_between_windows(run_dialog):
    run_dialog("""
      const a = createDialog('a'.repeat(43)), b = createDialog('b'.repeat(43));
      const initial = a.last('prepare-bambu-local');
      a.candidates(initial); a.search();
      const ids = [initial.requestId, a.last('prepare-bambu-local').requestId,
        b.last('prepare-bambu-local').requestId];
      assert.equal(new Set(ids).size, 3);
      assert.ok(ids.every(id => id.length <= 120));
      b.candidates(initial, {candidates: [{host: 'old-window.local'}]});
      assert.equal(b.elements.host.value, '');
    """)


def test_explicit_candidate_selection_clears_the_previous_code_and_write_consent(run_dialog):
    run_dialog("""
      const d = createDialog();
      d.input('host', 'manual.local'); d.input('secret', 'fixture-code'); d.check(true);
      d.candidates(d.last('prepare-bambu-local'), {candidates: [
        {host: 'printer-a.local', serial: 'A'}, {host: 'printer-b.local', serial: 'B'}]});
      d.choose(1);
      assert.equal(d.elements.host.value, 'printer-b.local');
      assert.equal(d.elements.serial.value, 'B');
      assert.equal(d.elements.secret.value, '');
      assert.equal(d.elements['material-write'].checked, false);
    """)


@pytest.mark.parametrize("enabled", [False, True])
def test_saved_effective_material_permission_is_displayed_without_new_consent(run_dialog, enabled):
    run_dialog("""
      const d = createDialog();
      assert.equal(d.elements['material-write'].checked, false);
      d.candidates(d.last('prepare-bambu-local'), {
        hasSavedConnection: true, materialWriteEnabled: %s, materialWriteSerial: 'FIXTURE-A'});
      assert.equal(d.elements['material-write'].checked, %s);
      d.input('secret', 'fixture-code'); d.submit();
      const request = d.last('configure-bambu-local');
      assert.equal(request.materialWriteEnabled, null);
      assert.equal(request.localDialogSession, 'session-one');
      assert.equal(request.source, 'filamenthub-plugin');
      assert.equal(request.bridgeSession, undefined);
    """ % (json.dumps(enabled), json.dumps(enabled)))


@pytest.mark.parametrize("chosen", [False, True])
def test_user_material_permission_choice_survives_initial_and_refresh_results(run_dialog, chosen):
    run_dialog("""
      const d = createDialog(); d.check(%s);
      d.candidates(d.last('prepare-bambu-local'), {
        materialWriteEnabled: %s, materialWriteSerial: 'FIXTURE-A'});
      assert.equal(d.elements['material-write'].checked, %s);
      d.search(); d.candidates(d.last('prepare-bambu-local'), {
        materialWriteEnabled: %s, materialWriteSerial: 'FIXTURE-A'});
      assert.equal(d.elements['material-write'].checked, %s);
      d.input('secret', 'fixture-code'); d.submit();
      assert.equal(d.last('configure-bambu-local').materialWriteEnabled, %s);
    """ % tuple(json.dumps(value) for value in (chosen, not chosen, chosen, not chosen, chosen, chosen)))


def test_new_connection_defaults_to_monitoring_and_repair_preserves_saved_permission(run_dialog):
    run_dialog("""
      const d = createDialog(); d.candidates(d.last('prepare-bambu-local'));
      assert.equal(d.elements['material-write'].checked, false);
      d.input('secret', 'fixture-code'); d.submit();
      assert.equal(d.last('configure-bambu-local').materialWriteEnabled, null);
      const repair = createDialog('repair-session');
      repair.candidates(repair.last('prepare-bambu-local'), {
        hasSavedConnection: true, materialWriteEnabled: true, materialWriteSerial: 'SAVED',
        candidates: [{host: 'saved.local', serial: 'SAVED', repair: true}]});
      assert.equal(repair.elements.secret.required, false);
      assert.equal(repair.elements.host.readOnly, true);
      assert.equal(repair.elements['material-write'].checked, true);
      repair.submit();
      assert.equal(repair.last('configure-bambu-local').accessCode, '');
      assert.equal(repair.last('configure-bambu-local').materialWriteEnabled, null);
    """)


def test_unknown_setting_is_not_a_false_choice_or_a_loaded_saved_policy(run_dialog):
    run_dialog("""
      const d = createDialog();
      d.candidates(d.last('prepare-bambu-local'), {materialWriteEnabled: null});
      assert.equal(d.elements['material-write'].checked, false);
      d.search(); d.candidates(d.last('prepare-bambu-local'), {
        materialWriteEnabled: true, materialWriteSerial: 'FIXTURE-A'});
      assert.equal(d.elements['material-write'].checked, true);
      d.search(); d.candidates(d.last('prepare-bambu-local'), {materialWriteEnabled: null});
      assert.equal(d.elements['material-write'].checked, true);
      d.input('secret', 'fixture-code'); d.submit();
      assert.equal(d.last('configure-bambu-local').materialWriteEnabled, null);
    """)


def test_selecting_another_serial_does_not_inherit_saved_write_permission(run_dialog):
    run_dialog("""
      const d = createDialog();
      d.candidates(d.last('prepare-bambu-local'), {hasSavedConnection: true,
        materialWriteEnabled: true, materialWriteSerial: 'SAVED', candidates: [
          {host: 'saved.local', serial: 'SAVED'},
          {host: 'saved-new-ip.local', serial: 'saved'},
          {host: 'other.local', serial: 'OTHER'}]});
      assert.equal(d.elements['material-write'].checked, true);
      d.choose(1);
      assert.equal(d.elements['material-write'].checked, true);
      d.choose(2);
      assert.equal(d.elements['material-write'].checked, false);
      d.choose(0);
      assert.equal(d.elements['material-write'].checked, true);
      d.input('serial', 'OTHER');
      assert.equal(d.elements['material-write'].checked, false);
      d.input('serial', 'saved');
      assert.equal(d.elements['material-write'].checked, true);
      d.input('secret', 'fixture-code'); d.submit();
      assert.equal(d.last('configure-bambu-local').materialWriteEnabled, null);
    """)


def test_empty_or_whitespace_fields_have_an_actionable_validation_message(run_dialog):
    run_dialog("""
      const d = createDialog(); d.candidates(d.last('prepare-bambu-local'));
      assert.equal(d.elements.form.noValidate, true);
      d.input('host', '   '); d.submit();
      assert.equal(d.elements.status.textContent, 'Address required');
      assert.equal(d.elements.host.attributes['aria-invalid'], 'true');
      assert.equal(d.focused(), 'host');
      d.input('host', 'printer.local'); d.input('secret', '   '); d.submit();
      assert.equal(d.elements.status.textContent, 'Code required');
      assert.equal(d.focused(), 'secret');
      assert.equal(d.last('configure-bambu-local'), undefined);
    """)


def test_message_failure_keeps_entered_code_and_allows_retry(run_dialog):
    run_dialog("""
      const d = createDialog(); d.candidates(d.last('prepare-bambu-local'));
      d.input('secret', 'fixture-code'); d.fail('configure-bambu-local'); d.submit();
      assert.equal(d.elements.status.textContent, 'Host message failed');
      assert.equal(d.elements.secret.value, 'fixture-code');
      assert.equal(d.elements.save.disabled, false);
      assert.equal(d.timers.size, 0);
      d.fail(''); d.submit();
      assert.equal(d.last('configure-bambu-local').accessCode, 'fixture-code');
      assert.equal(d.elements.secret.value, '');
    """)


def test_initial_message_failure_is_visible_and_does_not_leave_a_timer(run_dialog):
    run_dialog("""
      const d = createDialog('failed-session', 'prepare-bambu-local');
      assert.equal(d.elements.status.textContent, 'Host message failed');
      assert.equal(d.elements.save.disabled, false);
      assert.equal(d.elements.search.disabled, false);
      assert.equal(d.timers.size, 0);
    """)


def test_stale_wrong_binding_or_duplicate_results_cannot_close_the_dialog(run_dialog):
    run_dialog("""
      const d = createDialog(); d.candidates(d.last('prepare-bambu-local'));
      d.input('secret', 'fixture-code'); d.submit();
      const first = d.last('configure-bambu-local');
      d.result(first, {physicalPrinterId: 99}); d.result(first, {materialSystemId: 99});
      d.result({...first, requestId: 'foreign-request'});
      assert.equal(d.last('local-dialog-close'), undefined);
      d.result(first, {ok: false, code: 'bambuInvalid'});
      d.input('secret', 'fixture-code'); d.submit();
      const second = d.last('configure-bambu-local');
      assert.notEqual(first.requestId, second.requestId);
      d.result(first);
      assert.equal(d.last('local-dialog-close'), undefined);
      d.result(second); d.result(second);
      assert.equal(d.sent.filter(message => message.type === 'local-dialog-close').length, 1);
      assert.equal(d.last('local-dialog-close').outcome, 'saved');
    """)


def test_late_results_after_timeouts_cannot_overwrite_fields_or_close_the_dialog(run_dialog):
    run_dialog("""
      const d = createDialog(), search = d.last('prepare-bambu-local');
      d.expire(30000); d.input('host', 'manual.local'); d.input('secret', 'fixture-code');
      d.candidates(search);
      assert.equal(d.elements.host.value, 'manual.local');
      d.submit(); const request = d.last('configure-bambu-local');
      d.expire(120000); d.result(request);
      assert.equal(d.elements.status.textContent, 'Connection timed out');
      assert.equal(d.last('local-dialog-close'), undefined);
      assert.equal(d.elements.save.disabled, false);
    """)
