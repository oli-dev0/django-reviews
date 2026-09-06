const { test } = require('node:test');
const assert = require('node:assert/strict');
const { canDrift } = require('../../reviews/static/reviews/carousel.js');

test('motion pauses for reduced motion, hidden pages and reader interaction', () => {
    assert.equal(canDrift({}), true);
    for (const reason of ['reduced', 'hidden', 'interacting']) {
        assert.equal(canDrift({ [reason]: true }), false, reason);
    }
    assert.equal(canDrift({ interacting: true }), false);
    assert.equal(canDrift({ interacting: false }), true);
    assert.equal(canDrift({ hidden: false, reduced: true }), false);
});
