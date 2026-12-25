// Deep nesting must work, or at least fail as a JavaScript error
const chain = 'let r = 0;' + 'if (r >= 0) {'.repeat(12) + 'r = 1;' + '}'.repeat(12) + 'r'; console.log(eval(chain));
const elses = 'let e = 299;' + Array.from({ length: 300 }, (_, i) => `if (e === ${i}) e = 'hit${i}';`).join(' else ') + 'e'; console.log(eval(elses));
console.log(eval(Array.from({ length: 1000 }, (_, i) => i).join('+')), eval('"' + Array.from({ length: 500 }, () => 'a').join('"+"') + '"').length);
console.log(eval('(function(){ return '.repeat(12) + '7' + '})()'.repeat(12)), eval('['.repeat(60) + ']'.repeat(60)).length);
