const {test} = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');
const path = require('node:path');
test('split notices expire individually on timers and page resume', () => {
    let now = 0;
    const timers = [], listeners = {};
    const notices = [0, 1000, 259200000].map(ms => ({dataset:{remainingMs:String(ms)}, removed:false, remove(){this.removed=true;}}));
    vm.runInNewContext(fs.readFileSync(path.join(__dirname,'../static/split-notices.js'),'utf8'), {
        performance: {now:()=>now}, setTimeout:(fn,ms)=>timers.push([fn,ms]),
        document: {querySelectorAll:()=>notices, addEventListener:(e,fn)=>listeners[e]=fn},
        window: {addEventListener:(e,fn)=>listeners[e]=fn},
    });
    assert.deepEqual(notices.map(n=>n.removed), [true,false,false]);
    now=999; listeners.visibilitychange(); assert.equal(notices[1].removed,false);
    now=1000; timers[1][0](); assert.equal(notices[1].removed,true);
    now=259200000; listeners.pageshow(); assert.equal(notices[2].removed,true);
});
