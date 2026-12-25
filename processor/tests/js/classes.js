class A { #p = 1; static count = 0; x = this.init(); static #sp = 'sp'; static { A.boot = A.#sp + '!'; }
  constructor(v) { this.v = v; A.count++; } init() { return 'init'; } get p() { return this.#p; } set p(v) { this.#p = v * 2; }
  #priv() { return 'priv' + this.#p; } callPriv() { return this.#priv(); } static make(...a) { return new this(...a); } static isA(o) { return #p in o; }
  toString() { return `A(${this.v})`; } *[Symbol.iterator]() { yield this.v; yield this.#p; } ['comp' + 1]() { return 'c1'; } }
class B extends A { y = this.v + 1; constructor(v) { super(v * 2); this.z = super.toString(); } toString() { return 'B' + super.toString(); } get p() { return 'b' + super.p; } static make(...a) { return [super.make(...a), 'B']; } }
const a = new A(5), b = new B(5); a.p = 10; console.log(a, b, a.p, b.p, `${a} ${b}`, [...a], a.callPriv(), a.comp1());
console.log(A.count, A.boot, A.isA(b), A.isA({}), B.make(1), b instanceof A, B.name, A.length, Object.getPrototypeOf(B) === A, typeof A);
class C extends B { } console.log(new C(1).z, new C(2) instanceof B, new C(3)); class D extends Array { sum() { return this.reduce((x, y) => x + y, 0); } }
const d = D.from([1, 2, 3]); console.log(d, d.sum(), d.map(x => x * 2).sum(), d.length, d instanceof D, Array.isArray(d), d.filter(x => x > 1) instanceof D);
class E2 extends Error { constructor(m) { super(m); this.name = 'E2'; this.code = 42; } } try { throw new E2('bad'); } catch (e) { console.log(e.name, e.message, e.code, e instanceof E2, e instanceof Error, String(e), Object.prototype.toString.call(e)); }
try { A(); } catch (e) { console.log(e.message); } try { class X extends A { constructor() { this.a = 1; } } new X; } catch (e) { console.log(e.name, e.message); }
try { ({}).x.y; } catch (e) { console.log(e.message); } try { a.callPriv.call({}); } catch (e) { console.log(e.name, e.message); }
function Old(n) { if (!new.target) return new Old(n); this.n = n; } Old.prototype.get = function () { return this.n; }; console.log(Old(3).get(), new Old(4), Old.prototype.constructor === Old);
function Sub(n) { Old.call(this, n); } Sub.prototype = Object.create(Old.prototype, { constructor: { value: Sub } }); console.log(new Sub(8).get(), new Sub(1) instanceof Old);
const mk = () => class { static s = 1; f = 2; }; const K = mk(); console.log(K.name, new K(), K.s, class { }, class Foo extends A { });
const cls = []; for (let i = 0; i < 2; i++) { cls.push(class { v = i; static n = i * 2; me() { return super.toString().length + i; } }); } console.log(cls.map(c => [new c().v, c.n, new c().me()]));
class F { static #n = 0; static inc() { return ++F.#n; } h = () => this.q; q = 7; static async sa() { return 1; } } console.log(F.inc(), F.inc(), new F().h.call(null));
class G1 { constructor() { return { over: 1 }; } } console.log(new G1()); class Arrow extends A { constructor() { const f = () => super(9); f(); this.ok = this.v; } } console.log(new Arrow().ok);
console.log(Object.getOwnPropertyNames(A.prototype), Object.keys(new B(1))); class Acc { static get g() { return 'sg'; } } console.log(Acc.g, Object.getOwnPropertyDescriptor(Acc, 'g').get.name);
const o = { __proto__: { inherited: 1 }, own: 2 }; console.log(o.inherited, Object.keys(o), o.__proto__, 'inherited' in o, o.hasOwnProperty('inherited'));
class T { get [Symbol.toStringTag]() { return 'TT'; } static [Symbol.hasInstance](x) { return x === 1; } } console.log(String(new T()), 1 instanceof T, new (class { get [Symbol.toStringTag]() { return 'T2'; } })());
console.log({ [Symbol.toPrimitive](h) { return h; } } + '', `${{ toString() { return 'ts'; } }}`, +{ valueOf() { return 4; } }, { valueOf() { return 3; } } * 2);
