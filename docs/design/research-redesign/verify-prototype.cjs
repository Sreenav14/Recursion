// Offline. Uses the frontend's existing jsdom installation, with no app server.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const { JSDOM, VirtualConsole } = require('../../../apps/web/node_modules/jsdom');
const errors = [];
const console = new VirtualConsole();
console.on('jsdomError', error => errors.push(error));
const dom = new JSDOM(fs.readFileSync(__dirname + '/prototype.html', 'utf8'), {
  runScripts: 'dangerously',
  url: 'file:///prototype.html',
  virtualConsole: console,
  beforeParse(window) {
    // jsdom lacks the browser's native modal/focus and download implementations.
    window.HTMLDialogElement.prototype.showModal = function () { this.open = true; };
    window.HTMLDialogElement.prototype.close = function () {
      this.open = false;
      this.dispatchEvent(new window.Event('close'));
    };
    window.URL.createObjectURL = blob => { window.exported = blob; return 'blob:fixture'; };
    window.URL.revokeObjectURL = () => {};
    window.HTMLAnchorElement.prototype.click = function () { window.download = this.download; };
  },
});
const { window } = dom;
const $ = selector => window.document.querySelector(selector);
const click = selector => {
  const element = $(selector);
  assert(element, selector);
  element.click();
};
const action = name => click('[data-action="' + name + '"]');
const navigate = route => click('#global-nav [data-route="' + route + '"]');
const change = (selector, value, name = 'change') => {
  const element = $(selector);
  element.value = value;
  element.dispatchEvent(new window.Event(name, { bubbles: true }));
};
const submit = () => $('#intake').dispatchEvent(new window.Event('submit', { bubbles:true, cancelable:true }));
const see = pattern => assert.match($('#content').textContent, pattern);
const checks = [];
const passed = name => checks.push(name);

see(/What do you want to discover/);
assert.equal(window.document.querySelectorAll('#global-nav button').length, 4);
passed('Canonical workspace navigation');
change('#intake textarea','Study public transport policy','input');
submit();
see(/needs a supported research method/);
assert.equal($('[data-action=start]'),null);
passed('Unsupported input gives no run action');
navigate('home');
assert.equal($('#intake textarea').value,'Study public transport policy');
action('template-computation');
submit();
see(/Seeded integer workloads/);
assert.equal($('#threshold').closest('details').open,false);
action('start');
see(/Committed events/);
assert.equal(window.document.querySelectorAll('.run-nav button').length,5);
passed('Computation needs no retrieval resources and starts after approval');
action('advance');
see(/Correctness analyst started/);
see(/Baseline and first candidate started/);
see(/Evaluation waiting for evidence/);
passed('Concurrent lanes and evaluator dependency');
action('pause');
see(/Pausing/);
action('advance');
see(/Paused/);
assert.equal($('[data-action=advance]'),null);
action('resume');
action('advance');
see(/Admitted a follow-up specialist/);
see(/gain was below the threshold/);
change('#round','1');
assert.doesNotMatch($('.lane').textContent,/Admitted a follow-up specialist/);
change('#round','2');
see(/Admitted a follow-up specialist/);
action('format-list');
assert.equal($('.lane'),null);
passed('Pause safe point, evidence-driven iteration and log filter');
action('view-Agents');
const focusTarget=$('[data-action=agent-2]');
focusTarget.focus();
action('agent-2');
assert.equal($('#inspector').open,true);
assert.match($('#inspector-fields').textContent,/read_development_evidence/);
$('#inspector').close();
assert.equal(window.document.activeElement,focusTarget);
passed('Dynamic specialist inspection and focus return logic');
action('view-Experiments');
change('#stage','confirmation');
see(/No results for this stage/);
change('#stage','development');
see(/Below threshold/);
action('advance');
action('advance');
see(/Finalizing/);
action('advance');
change('#stage','confirmation');
assert.equal(window.document.querySelectorAll('tbody tr').length,2);
action('view-Findings');
see(/Simulated improvement confirmed/);
action('export');
assert.equal(window.download,'demo-001-simulated.json');
passed('Independent stage gating, sealed pair and labeled report export');
navigate('home');
action('template-retrieval');
submit();
assert.equal($('[data-action=start]').disabled,true);
see(/Strict absolute gain \(percentage points\)/);
action('resources-ready');
change('#threshold','20','input');
action('start');
for(let i=0;i<4;i++) action('advance');
action('view-Findings');
see(/Keep baseline/);
see(/No candidate qualified/);
passed('Retrieval readiness and strict no-gain path');
navigate('history');
see(/demo-001/);
see(/demo-002/);
navigate('projects');
change('#scope','Methods sandbox');
navigate('history');
see(/No preview runs/);
passed('Project isolate and in-session history');
navigate('home');
action('template-computation');
submit();
action('start');
action('advance');
action('cancel');
$('#cancel-dialog').returnValue='cancel';
$('#cancel-dialog').close();
see(/Canceling/);
action('advance');
action('view-Findings');
see(/Run canceled/);
passed('Cancellation settles and yields no final recommendation');

navigate('home');
change('#intake textarea','Improve this repository export','input');
const archiveInput=$('#repository-file');
const readMethods=['arrayBuffer','text','stream','slice'];
const archive=new window.File(['private content'],'<inventory>.zip');
for (const method of readMethods) archive[method]=()=>{ throw Error('Archive content accessed'); };
Object.defineProperty(archiveInput,'files',{value:[archive]});
archiveInput.dispatchEvent(new window.Event('change',{bubbles:true}));
assert.match($('#source-status').textContent,/<inventory>\.zip/);
assert.equal($('#source-status').children.length,0);
submit();
see(/has no ingested snapshot/);
assert.equal($('[data-action=start]'),null);
passed('Repository attachment is local metadata and unknown snapshot blocks execution');

navigate('home');
action('template-repository');
submit();
see(/Export handler → row formatter → catalog boundary/);
action('path-3');
assert.match($('#inspector-fields').textContent,/Excluded/);
$('#inspector').close();
assert.equal($('[data-action=start]').disabled,true);
change('#baseline-mode','mismatch');
action('baseline-check');
see(/Candidate execution is blocked/);
assert.equal($('[data-action=start]').disabled,true);
change('#baseline-mode','match');
action('baseline-check');
see(/Four example cases agree/);
assert.equal($('[data-action=start]').disabled,false);
passed('Scope shows excluded files and equivalence gates repository execution');

action('start');
action('advance');
see(/Code path specialist started/);
see(/First isolated candidate started/);
action('view-Resources');
action('reference-source');
assert.match($('#inspector-fields').textContent,/No repository data or query was sent externally/);
$('#inspector').close();
action('advance');
action('view-Agents');
action('agent-2');
assert.match($('#inspector-fields').textContent,/preserve output rows/);
$('#inspector').close();
action('view-Experiments');
see(/Rejected · dropped duplicate rows/);
assert.equal($('.metrics > div:nth-child(2) dd').textContent,'—');
action('advance');
action('advance');
change('#stage','validation');
assert.equal(window.document.querySelectorAll('tbody tr').length,2);
action('advance');
action('view-Code');
see(/Integration checks pending/);
assert.match($('.diff').textContent,/lookup_many/);
action('view-Findings');
see(/Report pending/);
action('advance');
see(/Recommended patch · Batch catalog lookups/);
assert.doesNotMatch($('#content').textContent,/Apply patch|Push changes/);
action('view-Code');
see(/Validated on pinned source/);
see(/caller smoke check/);
passed('Parallel repository research, discarded wrong candidate, sealed result and read-only patch review');

navigate('home');
action('template-repository');
submit();
change('#target-mode','changed');
action('baseline-check');
action('start');
for(let i=0;i<6;i++) action('advance');
action('view-Findings');
see(/Patch recommendation blocked · Stale target/);
action('report');
assert.match($('#inspector-fields').textContent,/patch_recommendedfalse/);
$('#inspector').close();
passed('Confirmed experiment cannot recommend a patch to a stale target');

const visuals={
  attachment:/Example snapshot/, scope:/Experiment scope/, blocked:/Candidate execution is blocked/,
  activity:/Admitted a follow-up specialist/, evidence:/Bulk-read semantics/,
  experiments:/Rejected · dropped duplicate rows/, diff:/Validated on pinned source/,
  patch:/Recommended patch/, stale:/Patch recommendation blocked/,
};
for (const [name,expected] of Object.entries(visuals)) {
  const visual = new JSDOM(fs.readFileSync(__dirname + '/prototype.html','utf8'),{
    url:'file:///prototype.html#reference/'+name, runScripts:'dangerously', virtualConsole:console,
  });
  assert.match(visual.window.document.querySelector('#content').textContent,expected);
  visual.window.close();
}
passed('Nine direct visual references open the expected repository review screens');
assert.deepEqual(errors,[]);
process.stdout.write(JSON.stringify({passed:checks.length,checks},null,2)+'\n');
window.close();
