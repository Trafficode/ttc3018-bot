const assert = require('node:assert/strict');
const {test} = require('node:test');

async function fixture() {
  const {attachPullToRefresh} = await import('../ui/src/pull-to-refresh.js');
  const listeners = new Map();
  const hints = [];
  let refreshes = 0;
  let prevented = 0;
  let complete;
  const root = {
    modal: false,
    querySelector: () => root.modal,
    addEventListener: (type, handler) => listeners.set(type, handler),
    removeEventListener: type => listeners.delete(type),
  };
  const disconnect = attachPullToRefresh(root, hint => hints.push(hint), () => {
    refreshes++;
    return new Promise(resolve => { complete = resolve; });
  });
  function touch(type, clientY, changes = {}) {
    const point = {identifier: 1, clientX: 100, clientY};
    return listeners.get(type)?.({
      touches: type === 'touchend' ? [] : [point], changedTouches: [point],
      cancelable: true, preventDefault: () => prevented++,
      target: {closest: () => null}, ...changes,
    });
  }
  return {root, hints, touch, disconnect, refreshes: () => refreshes, prevented: () => prevented, finish: () => complete()};
}

test('a downward touch pull refreshes data once after release', async () => {
  const {touch, hints, refreshes, prevented, finish, disconnect} = await fixture();
  touch('touchstart', 80);
  touch('touchmove', 105);
  touch('touchmove', 190);
  assert.deepEqual(hints, ['pulling', 'ready']);
  assert.equal(refreshes(), 0);
  const refresh = touch('touchend', 190);
  assert.deepEqual(hints, ['pulling', 'ready', 'refreshing']);
  assert.equal(prevented(), 3);
  touch('touchstart', 80);
  touch('touchend', 190);
  assert.equal(refreshes(), 1);
  finish();
  await refresh;
  assert.deepEqual(hints, ['pulling', 'ready', 'refreshing', '']);
  disconnect();
  touch('touchstart', 80);
  touch('touchend', 190);
  assert.equal(refreshes(), 1);
});

test('short, sideways, canceled and multiple-touch gestures do not refresh', async () => {
  const {touch, refreshes} = await fixture();
  touch('touchstart', 80);
  touch('touchmove', 110);
  touch('touchend', 120);
  touch('touchstart', 80);
  touch('touchmove', 92, {touches:[{identifier:1,clientX:150,clientY:92}]});
  touch('touchend', 185);
  touch('touchstart', 80);
  touch('touchmove', 175);
  touch('touchcancel', 175);
  touch('touchend', 175);
  touch('touchstart', 80);
  touch('touchstart', 80, {touches:[{identifier:1},{identifier:2}]});
  touch('touchend', 185);
  touch('touchstart', 80);
  touch('touchmove', 175);
  touch('touchend', 125);
  assert.equal(refreshes(), 0);
});

test('touches on controls, in dialogs or on later pages never capture the scroll', async () => {
  const {root, touch, prevented, refreshes} = await fixture();
  touch('touchstart', 80, {target: {closest: selector => selector.startsWith('button') ? {} : null}});
  touch('touchmove', 175);
  touch('touchend', 185);
  touch('touchstart', 80, {target: {closest: selector => selector === '.mobile-page-window' ? {scrollTop: 140} : null}});
  touch('touchmove', 175);
  touch('touchend', 185);
  root.modal = true;
  touch('touchstart', 80);
  touch('touchmove', 175);
  touch('touchend', 185);
  root.modal = false;
  touch('touchstart', 80);
  touch('touchmove', 0);
  touch('touchend', 0);
  assert.equal(prevented(), 0);
  assert.equal(refreshes(), 0);
});
