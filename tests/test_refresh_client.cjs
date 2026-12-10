const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const template = fs.readFileSync(path.join(__dirname, '../templates/index.html'), 'utf8');
const source = template.slice(template.indexOf('async function refreshRequest('), template.indexOf('function refreshData('));
function client(fetch) {
    const context = vm.createContext({fetch, setTimeout: callback => callback()});
    vm.runInContext(source, context);
    return context;
}
function json(data, status = 200) {
    return {ok: status < 400, status, headers: new Headers({'content-type': 'application/json'}), json: async () => data};
}
test('HTML gateway errors produce a useful message without parsing HTML', async () => {
    const context = client(async () => ({status: 504, ok: false,
        headers: new Headers({'content-type': 'text/html'}),
        json: () => { throw new Error('HTML must not be parsed'); }}));
    await assert.rejects(context.waitForRefresh(), /Server temporarily unavailable \(HTTP 504\)/);
});
test('starts once, polls running work, and returns the completed result', async () => {
    const calls = [];
    const responses = [json({status: 'running', job_id: 'abc'}, 202),
        json({status: 'running'}, 202), json({status: 'ok'})];
    const context = client(async (url, options) => { calls.push([url, options]); return responses.shift(); });
    assert.equal((await context.waitForRefresh()).status, 'ok');
    assert.deepEqual(calls.map(call => call[0]), ['/refresh/start', '/refresh/status/abc', '/refresh/status/abc']);
    assert.equal(calls[0][1].method, 'POST');
});
test('server restart and network failures give actionable errors', async () => {
    await assert.rejects(client(async () => json({message: 'Refresh interrupted by a server restart.'}, 404)).waitForRefresh(), /server restart/);
    await assert.rejects(client(async () => { throw new TypeError('Failed to fetch'); }).waitForRefresh(), /Cannot reach the server/);
});
test('malformed JSON produces a readable failure', async () => {
    const response = json({});
    response.json = async () => { throw new SyntaxError('Unexpected token'); };
    await assert.rejects(client(async () => response).waitForRefresh(), /Invalid server response/);
});
