(function (root) {
    'use strict';
    // Python str.strip whitespace, including C0 separators and excluding BOM.
    const trim = /^[\u0009-\u000d\u001c-\u0020\u0085\u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000]+|[\u0009-\u000d\u001c-\u0020\u0085\u00a0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000]+$/gu;
    function normalize(value) {
        return value.replace(/\r\n?/g, '\n').replace(trim, '');
    }
    function count(value) {
        return Array.from(normalize(value)).length;
    }
    const helper = { normalize, count };
    if (typeof module !== 'undefined' && module.exports) module.exports = helper;
    else root.ReviewText = helper;
}(globalThis));
