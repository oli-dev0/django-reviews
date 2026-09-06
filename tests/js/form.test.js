const test = require('node:test');
const assert = require('node:assert/strict');
const {responseKind} = require('../../reviews/static/reviews/form.js');
const formURL = 'https://example.test/fr/reviews/schrijven/';
const successURL = 'https://example.test/fr/reviews/bedankt/';
function response(overrides = {}) {
    return {status: 200, redirected: false, url: formURL,
        headers: new Headers({'content-type': 'text/html; charset=utf-8'}), ...overrides};
}
test('only expected form statuses and exact language-preserving success redirects pass', () => {
    for (const status of [200, 429, 503]) {
        assert.equal(responseKind(response({status}), formURL, successURL), 'form');
    }
    assert.equal(responseKind(response({redirected: true, url: successURL}), formURL, successURL), 'success');
    for (const overrides of [
        {status: 403}, {status: 500}, {status: 204}, {status: 302},
        {headers: new Headers()}, {headers: new Headers({'content-type': 'application/json'})},
        {url: successURL}, {redirected: true},
        {redirected: true, url: successURL.replace('/fr/', '/nl/')},
        {redirected: true, url: successURL + '?text=private'},
        {redirected: true, url: successURL.replace('example.test', 'example.com')},
        {url: formURL + '?unexpected=1'},
    ]) {
        assert.equal(responseKind(response(overrides), formURL, successURL), 'unexpected');
    }
});
test('local preview requires the exact language query on both destinations', () => {
    const form = 'http://localhost:8000/preview/reviews/schrijven/?lang=en';
    const success = 'http://localhost:8000/preview/reviews/bedankt/?lang=en';
    assert.equal(responseKind(response({url: form}), form, success), 'form');
    assert.equal(responseKind(response({url: success, redirected: true}), form, success), 'success');
    assert.equal(responseKind(response({url: success.replace('?lang=en', ''), redirected: true}), form, success), 'unexpected');
});
