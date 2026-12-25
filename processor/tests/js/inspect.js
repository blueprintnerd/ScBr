const log = console.log;
log({ a: { b: { c: { d: 1 } } } }, [[[[1]]]], { f() { }, g: class Z { }, h: Symbol('q') }, { 'a-b': 1, 2: 3, $x: 1 });
log(Array.from({ length: 120 }, (_, i) => i)); log(Array.from({ length: 30 }, (_, i) => 'item' + i)); log(Array.from({ length: 7 }, (_, i) => ({ i })));
log({ name: 'a long enough name to wrap', description: 'another long string that goes past the line', n: 12345, nested: { x: 1, y: [1, 2, 3] } });
const c = { name: 'c' }; c.self = c; c.list = [c, { c }]; log(c); log([['a', 1], ['b', 2]], [{ a: 1, b: 2 }, { a: 3, b: 4 }], [[]], [{}], { a: [], b: {} });
log(new Map([['k', { a: [1, 2, { b: 3 }] }], ['j', new Map([[1, 2]])]]), new Set([[1, 2], 'x']), [new Map(), new Set([1])]); log('%s is %d years and %i, %f, %j %%', 'Bob', 42.5, 42.9, 1.5, { a: 1 }, 'extra', { z: 1 }); log('100%', 5, '%s'); log('a\nb', ['a\nb']); log();
log(Object.create(null), Object.create({ x: 1 }), Object.create(class Foo { }.prototype), new (class Foo { constructor() { this.a = 1; } })(), [1.5, -2, 'x', null, undefined, true]); log([1.25, 100, 3, 4, 5, 6, 7, 8], ['a', 'bb', 'ccc', 'dddd', 'eeeee', 'ffffff', 'g']); log({ und: undefined, nul: null, fn: () => { }, date: new Date(0), re: /x/g, err: null });
console.group('G'); console.log('in\ntwo'); console.group(); console.info('deep'); console.groupEnd(); console.groupEnd(); console.log('out'); console.count(); console.count(); console.count('z'); (function () { log(arguments); })(1, 'a'); log(Object.assign(() => { }, { a: 1 }), Object.assign([1, 2], { k: 'v' }), [, 'a', , ,], [undefined, , 3]);
