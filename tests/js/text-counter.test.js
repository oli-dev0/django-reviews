const test = require('node:test');
const assert = require('node:assert/strict');
const {normalize, count} = require('../../reviews/static/reviews/text-counter.js');
const fixtures = require('./text-fixtures.json');

test('Python newline, whitespace and Unicode code-point parity', () => {
    for (const fixture of fixtures) {
        assert.equal(normalize(fixture.input), fixture.cleaned);
        assert.equal(count(fixture.input), fixture.count);
    }
});
test('limit counts cleaned code points without truncating excess', () => {
    for (const size of [79, 80, 81, 99, 100, 101, 254, 255, 256, 999, 1000, 1001]) {
        const input = `\u0085${'😀'.repeat(size)}\r\n`;
        assert.equal(count(input), size);
        assert.equal(normalize(input), '😀'.repeat(size));
    }
});
