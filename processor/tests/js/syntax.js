// Scoping, closures, destructuring, control flow
var fns = []; for (let i = 0; i < 3; i++) fns.push(() => i); console.log(fns.map(f => f()));
var fv = []; for (var j = 0; j < 3; j++) fv.push(() => j); console.log(fv.map(f => f()));
for (const k of ['a', 'b']) { let q = k + k; fns.push(function () { return q + k; }); }
console.log(fns[3](), fns[4]());
let w = 0; const ws = []; while (w < 3) { let z = w * 10; ws.push(() => z++); w++; } console.log(ws[1](), ws[1](), ws[2]());
outer: for (let a = 0; a < 4; a++) { for (let b = 0; b < 4; b++) { if (b == 2) continue outer; if (a == 2) break outer; console.log(a, b); } }
blk: { console.log('in'); if (fns.length) break blk; console.log('never'); }
function sw(x) { switch (x) { case 1: return 'one'; case '1': return 'str'; case 2: case 3: x = 'fall'; default: return 'd' + x; case 9: return 'nine'; } }
console.log(sw(1), sw('1'), sw(2), sw(3), sw(7), sw(9));
for (let i = 0; i < 5; i++) { switch (i) { case 1: continue; case 3: break; default: console.log('sw', i); } }
for (let i = 0; i < 4; i++) { try { if (i == 1) continue; if (i == 3) break; console.log('t', i); } finally { console.log('f', i); } }
l2: for (let i = 0; i < 3; i++) { for (;;) { try { continue l2; } finally { console.log('fin', i); } } }
do { var once = 1; if (once) continue; } while (false); console.log(once);
function ft() { try { return 'try'; } finally { console.log('finally'); } } console.log(ft());
function fo() { for (const x of [1, 2, 3]) { try { throw x; } catch (e) { if (e == 2) return 'got' + e; } } } console.log(fo());
const { a, b: { c = 5, ...others } = {}, ...rest } = { a: 1, b: { d: 2, e: 3 }, f: 4, g: 5 }; console.log(a, c, others, rest);
const [x, , y = 10, ...zs] = [1, 2, undefined, 4, 5]; console.log(x, y, zs);
let m = 1, n = 2;[m, n] = [n, m]; console.log(m, n);
const ob = {}; [ob.x, ob['y']] = 'hi'; ({ p: ob.z = 7 } = {}); console.log(ob);
function dp({ a = 1, b } = {}, [c2, d] = [3, 4], ...r) { return [a, b, c2, d, r]; } console.log(dp(), dp({ b: 2 }, 'xy', 8, 9), dp.length);
function defs(a, b = a + 1, c = () => a + b) { a = 10; return [a, b, c()]; } console.log(defs(1));
function args() { return arguments.length + [].slice.call(arguments, 1).join('-'); } console.log(args(1, 2, 3));
console.log(((a, b) => a + b)(1, 2), (a => ({ a }))(5), (() => { })());
console.log(typeof undefined, typeof null, typeof (() => 1), typeof nope, typeof 1n, typeof Symbol());
var o2 = { get v() { return this._v || 'none'; }, set v(x) { this._v = x + '!'; }, ['co' + 'mp']: 1, 'quo-ted': 2, 3: 4, m() { return super.toString === Object.prototype.toString; }, async am() { }, *g() { } };
o2.v = 'set'; console.log(o2.v, o2.comp, o2['quo-ted'], o2[3], o2.m(), o2);
console.log(o2?.nope?.deep.er, o2.nope?.(), o2?.m?.(), o2?.['v'], null ?? 'dflt', 0 ?? 1, 0 || 2, 1 && 3);
let la = null; la ??= 5; la ||= 6; la &&= 7; console.log(la); const lo = { n: 0 }; lo.n ||= 4; lo.k ??= 'k'; lo.n += 2; lo.n **= 2; console.log(lo);
let u = 5; console.log(u++, ++u, u--, --u, -u, +'3', ~u, !u, void 0); const ar = [1, 2]; ar[0]++; ++ar[1]; console.log(ar, ar[0]++ + ar[0]);
console.log(`a${1 + 1}b${`n${'x'}`}`, ((s, ...v) => s.raw.join('|') + v)`q\n${1}w${2}`);
console.log(1 < 2 < 3, 3 > 2 > 1, '2' > '12', 2 > '12', null >= 0, undefined == null, NaN != NaN, '1' == 1, [] == '', [1] == 1);
console.log(typeof hoisted, hoisted()); function hoisted() { return 'h'; }
{ function inner() { return 'block'; } } console.log(inner());
try { tdz; let tdz = 1; } catch (e) { console.log(e.name + ': ' + e.message); }
try { const cc = 1; cc = 2; } catch (e) { console.log(e.name + ': ' + e.message); }
try { undefinedVar; } catch (e) { console.log(e.name + ': ' + e.message); }
try { null.foo; } catch (e) { console.log(e.name + ': ' + e.message); }
try { let q; q.foo = 1; } catch (e) { console.log(e.name + ': ' + e.message); }
try { let q = {}; q.foo(); } catch (e) { console.log(e.name + ': ' + e.message); }
try { let q = {}; q.a.b(); } catch (e) { console.log(e.name + ': ' + e.message); }
try { let q = 5; q(); } catch (e) { console.log(e.name + ': ' + e.message); }
try { new (() => { })(); } catch (e) { console.log(e.name + ': ' + e.message); }
try { let notIter = 5; const [a] = notIter; } catch (e) { console.log(e.name + ': ' + e.message); }
try { (function f() { f(); })(); } catch (e) { console.log(e.name + ': ' + e.message); }
var i1 = 1, s = 0; for (; i1 < 10; i1 += 3) s += i1; console.log(s, i1);
for (var key in { z: 1, 2: 1, a: 1, 1: 1 }) console.log(key); for (const c of 'a😀b') console.log(c, c.length);
var fact = function me(n) { return n < 2 ? 1 : n * me(n - 1); }; console.log(fact(10), fact.name, (() => { }).name, (class Q { }).name);
console.log([, 1, , 2,], [1, 2, 3,].length, [...'abc', ...new Set([1, 1, 2])], { ...{ a: 1 }, b: 2, ...null });
if (0) console.log('no'); else if ('') console.log('no'); else console.log('else'); var re = /[/]\/(\d+)/g; console.log(re.exec('//42')[1], 4 / 2 / 1);
console.log(0.1 + 0.2, 1e21, 1e-7, 123456789012345680000, 0xff, 0b11, 0o17, .5, 5., 1_000, -0, 0 === -0, 1 / -0, 5 % -3, -5 % 3, 2 ** 10, 2 ** -1, 7 / 2 | 0, -7 >> 1, -7 >>> 28, 1 << 31, 5 & 3, 5 | 3, 5 ^ 3);
var self = this; console.log(this === self, (function () { return typeof this; })(), (function () { 'use strict'; return this; })());
console.log((function () { return typeof arguments; })(), (() => { try { return 1; } finally { } })(), [1, 2, 3].includes(2) ? 'y' : 'n');
var async = 1, of = 2, get = 3, let_ = 4; console.log(async + of + get); a1: a2: for (; ;) { break a1; }
var seq = (1, 2, 3); console.log(seq, new Date(0).getTime(), new (class { constructor(v) { this.v = v; } })(3).v); var \u0061bc = 9; console.log(abc);
