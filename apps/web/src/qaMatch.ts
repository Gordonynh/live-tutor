// Local stand-in for the tutor service's qa matcher (MVP-ARCH §9.2), so a
// lesson can answer questions with no server: golden fixtures, or the session socket is down.
//
// This is a line-by-line mirror of services/tutor/tutor/live/brain.py; the rules are described
// there (reading a phrase, the lexicon of a lesson, stage 1: trigger phrases, stage 2: notions).
// Both are held to fixtures/qa_vectors.json (branch and score of every vector), so change them
// together and re-run `scripts/py python fixtures/tools/build_qa_vectors.py`. The substance names in
// qaNames.ts are written by that tool from the kernel's tables.
import type { Lesson, Qa } from '@lt/contracts';
import { ELEMENT_ZH, MOL_ZH, SOLUTION_ZH, SPECIES_ZH } from './qaNames';

export const QA_THRESHOLD = 0.57;

// stage 2 (notions)
const NAME_WEIGHT = 1.5; // a name against a topic of weight 1
const UNKNOWN_WEIGHT = 1.0; // a topic no branch has
const ANSWER_FACT = 0.8; // covered only by the answer, question of fact
const ANSWER_EXPLAIN = 0.3; // covered only by the answer, why / how
const TOPIC_MIN = 0.5; // share of the topic weight that must be covered
const MARGIN = 0.1; // lead over the next branch
const TEXT_SHARE = 0.15; // how much of the stage-1 score counts when branches are ranked
const NO_CONTENT = 0.3; // stage 1: question and trigger both have topics and share none
const NUM_MISS = 0.3; // stage 1: the branch never says a numeral the question says
const PART_SCORE = 0.6; // a question that only names a part, sent to that part's branch

/** NFKC, lower case, letters and digits only. */
export function normalizeText(s: string): string {
  return s.normalize('NFKC').toLowerCase().replace(/[^\p{L}\p{N}]/gu, '');
}

// ---- reading a phrase (keep in step with brain.py) ----

// applied in order to the NFKC, upper-cased phrase
const FOLDS: readonly (readonly [string, string])[] = [
  ['⊥', '垂直'], ['⟂', '垂直'], ['∥', '平行'], ['//', '平行'], ['∠', '角'], ['△', '三角形'], ['√', '根号'],
  ['°', '度'], ['=', '等于'],
  ['SIN', '正弦'], ['COS', '余弦'], ['TAN', '正切'], ['MOL', '摩尔'],
  ['互相垂直', '垂直'], ['相互垂直', '垂直'], ['垂直于', '垂直'], ['平行于', '平行'],
  ['一样长', '相等'], ['一样大', '相等'],
  ['为什么会', '为什么'], ['为啥', '为什么'], ['为何', '为什么'], ['凭什么', '为什么'], ['怎么会', '为什么'],
  ['怎么样', '怎么'], ['怎样', '怎么'], ['如何', '怎么'], ['咋', '怎么'], ['是怎么', '怎么'],
  // longer wordings first: each is replaced in turn
  ['没有听懂', '不懂'], ['没太听懂', '不懂'], ['没听明白', '不懂'], ['听不太懂', '不懂'], ['不太明白', '不懂'],
  ['没太明白', '不懂'], ['没听懂', '不懂'], ['听不懂', '不懂'], ['没看懂', '不懂'], ['看不懂', '不懂'],
  ['不太懂', '不懂'], ['没太懂', '不懂'], ['不明白', '不懂'], ['不理解', '不懂'], ['没明白', '不懂'],
  ['没搞懂', '不懂'], ['搞不懂', '不懂'], ['没弄懂', '不懂'], ['弄不懂', '不懂'], ['没懂', '不懂'],
  ['没有跟上', '不懂'], ['没跟上', '不懂'], ['跟不上', '不懂'], ['没听清楚', '不懂'], ['没听清', '不懂'],
  ['听不清', '不懂'], ['没反应过来', '不懂'],
  ['再说一遍', '再讲一遍'], ['再讲一次', '再讲一遍'], ['再说一次', '再讲一遍'], ['再讲一下', '再讲一遍'],
  ['再说一下', '再讲一遍'], ['重新讲', '再讲'], ['重讲', '再讲'],
  ['等于多少', '多少'], ['是多少', '多少'], ['等于几', '多少'], ['有多长', '多少'], ['多长', '多少'], ['多大', '多少'],
  ['两', '二'],
];
const FILLERS: readonly string[] = [
  '不懂', '老师', '请问', '我想问', '想问', '那个', '这个', '一下', '就是', '到底', '究竟',
  '啊', '呢', '吗', '呀', '吧', '嘛', '哦', '嗯', '呃', '的', '了', '我',
];
// question words, looked for in this order after FOLDS; each occurrence is taken out before the next
const INTENTS: readonly (readonly [string, string])[] = [
  ['不懂', 'lost'], ['再讲一遍', 'lost'], ['再讲', 'lost'],
  ['为什么', 'why'], ['怎么就', 'why'], ['原因', 'why'],
  ['是不是', 'yn'], ['能不能', 'yn'], ['可不可以', 'yn'], ['行不行', 'yn'], ['对不对', 'yn'], ['要不要', 'yn'],
  ['是否', 'yn'], ['吗', 'yn'],
  ['什么意思', 'def'], ['什么叫', 'def'],
  ['怎么', 'how'], ['多少', 'num'], ['几', 'num'],
  ['什么', 'what'], ['哪个', 'what'], ['哪些', 'what'], ['哪种', 'what'], ['哪', 'what'], ['谁', 'what'],
];
const EXPLAIN: readonly string[] = ['why', 'how', 'def']; // asks for an explanation, not for a fact
// which trigger intents answer a question that has names and no topics
const ANSWERS: Record<string, readonly string[]> = {
  why: ['why'], how: ['how'], num: ['num', 'how'],
  def: ['def', 'what'], what: ['what'], yn: ['yn'],
  lost: ['why', 'how', 'def', 'num', 'what', 'yn', 'lost'],
};
const CUTS = '是这那就也都里'; // topics do not run across these
const STOPS: readonly string[] = ['出来', '来的']; // nor across these: they say a result came out, not which
const CUT = '|';
const ZH = '零一二三四五六七八九';
const CN_PART: Record<string, string> = { 一: '1', 二: '2', 三: '3' };
const PART_RE = /第\(?([一二三123])\)?(?:个)?(?:小)?(?:问题|问|题)|(?<![A-Z0-9])\(([123])\)(?:小)?(?:问题|问|题)?/g;
const FUNC_RE = /(?<![A-Z0-9])([A-Z])('?)\(\s*(?:([-+]?)\s*([0-9]+)|(负?)([零一二三四五六七八九十]+)|(X))\s*\)/g;
const POLARITY_RE = /(?<![A-Z0-9)])([-+])(?=[0-9])/g;
const DIGITS_RE = /(?<![A-Z0-9#])([0-9]+)(?:\.([0-9]+))?/g;
const FRACTION_RE = /(?<![A-Z0-9#./])([0-9]+)\/([0-9]+)(?![0-9./])/g; // 2/3 → 三分之二
// v0.3 (docs/V03-ARCH.md §7). People of a pedigree chart: Ⅱ-2 (NFKC: II-2), II2, 二代二号, 三号
const ROMANS: readonly string[] = ['I', 'II', 'III', 'IV', 'V'];
const PERSON_RE = /(?<![A-Za-z0-9])(III|II|IV|I|V)[-‐–— ]?([1-9][0-9]?)(?![0-9A-Za-z])/g;
const PERSON_ZH_RE = /第?([一二三四五1-5])代的?第?([一二三四五六七八九1-9])号/g;
const NUMBER_ZH_RE = /(?<![0-9一二三四五六七八九十])([一二三四五六七八九1-9])号/g;
// kinship words of a pedigree lesson (FIX3 §3), longest first: each is read as the role after the colon.
// 男孩子 is not 孩子, 祖父母 is not 父母.
const ROLE_WORDS: readonly (readonly [string, string])[] = [
  ['爸爸和妈妈', '父母'], ['父亲和母亲', '父母'], ['爸爸妈妈', '父母'], ['父亲母亲', '父母'], ['父母亲', '父母'],
  ['爸妈', '父母'], ['双亲', '父母'], ['父母', '父母'],
  ['爸爸', '父亲'], ['父亲', '父亲'], ['妈妈', '母亲'], ['母亲', '母亲'],
  ['妻子', '妻子'], ['老婆', '妻子'], ['丈夫', '丈夫'], ['老公', '丈夫'], ['配偶', '配偶'],
  ['孩子', '孩子'], ['小孩', '孩子'], ['子女', '孩子'], ['儿子', '儿子'], ['女儿', '女儿'],
];
const ROLE_OF = new Map(ROLE_WORDS);
const ROLE_ALT = '(?<![祖岳男女])(?:' + ROLE_WORDS.map(([w]) => w).join('|') + ')';
const ROLE_RE = new RegExp(ROLE_ALT, 'g');
const KIN_RE = new RegExp('([\\ue000-\\uf8ff])\\s*的?\\s*(' + ROLE_ALT + ')', 'g'); // Ⅱ-2 的父母: a person's slot, then a role
const KIN_UNIQUE: readonly string[] = ['父母', '父亲', '母亲', '妻子', '丈夫']; // said alone, these are someone when the chart has only one
// genotypes, read before the phrase is upper-cased: X 大 A X 小 a, XAXa, XaY, 大 A 小 a, Aa; a lone 大 A is the allele
const GENO_X_ZH_RE = /X\s*([大小])\s*([A-Za-z])\s*(?:X\s*([大小])\s*([A-Za-z])|Y)/g;
const GENO_X_RE = /(?<![A-Za-z])X([A-HJ-UWZa-hj-uwz])(?:X([A-HJ-UWZa-hj-uwz])|Y)(?![A-Za-z])/g;
const GENO_ZH_RE = /([大小])\s*([A-Za-z])(?:\s*([大小])\s*([A-Za-z]))?(?![A-Za-z])/g;
const GENO_RE = /(?<![A-Za-z])([A-HJ-UWZa-hj-uwz])([A-HJ-UWZa-hj-uwz])(?![A-Za-z0-9])/g;
// hybridisations of a mol3d lesson: sp3, sp³, s p 三, sp3d2
const HYBRID_RE = /(?<![A-Za-z])[Ss]\s*[Pp](?:\s*([23²³二三])(?:\s*[Dd](?:\s*([2²二]))?)?)?(?![A-Za-z])/g;
const HYBRID_N: Record<string, string> = { '2': '2', '²': '2', 二: '2', '3': '3', '³': '3', 三: '3' };
const zhDigit = (c: string): number => (ZH.includes(c) ? ZH.indexOf(c) : Number(c));
const TOKEN_RE = /(?<![A-Z])[A-Z][A-Z0-9]*/g; // a formula, possibly after its coefficient
const SLOT0 = 0xe000; // private use: the n-th name found before the letters are read
const NAME_RE = /([A-Z][0-9]*(?:[ \-_]*[A-Z][0-9]*)*)|#([123])|([-])/g;
const POINT_RE = /[A-Z][0-9]*/g;
const NUM_RE = /[零一二三四五六七八九十百千]+/g;
const NOT_TEXT_RE = /[^一-鿿0-9]/g;
const CLAUSE_RE = /[，。；：？！,;:?!]/;
const STRENGTHS: readonly string[] = ['浓', '稀'];

/** A run of digits as it is said: 16 → 十六, 120 → 一百二十, 105 → 一百零五; five digits and more,
 *  or a leading zero, digit by digit. */
export function zhNumber(digits: string): string {
  if (digits.length > 4 || (digits.length > 1 && digits[0] === '0')) return [...digits].map((c) => ZH[Number(c)]).join('');
  const n = Number(digits);
  if (n === 0) return ZH[0]!;
  let out = '';
  let gap = false;
  for (const [unit, name] of [[1000, '千'], [100, '百'], [10, '十'], [1, '']] as const) {
    const d = Math.floor(n / unit) % 10;
    if (d === 0) {
      gap = out.length > 0;
      continue;
    }
    out += (gap ? ZH[0] : '') + ZH[d] + name;
    gap = false;
  }
  return out.startsWith('一十') ? out.slice(1) : out;
}

/** 零 … 九十九 as digits (the argument of f(负二)); anything else is kept as it is. */
function zhValue(s: string): string {
  const at = s.indexOf('十');
  if (at >= 0) {
    const [tens, ones] = [s.slice(0, at), s.slice(at + 1)];
    const digit = (c: string): boolean => ZH.indexOf(c) >= 1;
    if (tens.length <= 1 && ones.length <= 1 && [...(tens + ones)].every(digit)) {
      return String((tens ? ZH.indexOf(tens) : 1) * 10 + (ones ? ZH.indexOf(ones) : 0));
    }
    return s;
  }
  return s.length === 1 ? String(ZH.indexOf(s)) : s;
}

const formulaKey = (formula: string): string => formula.toUpperCase().replace(/[^A-Z0-9]/g, '');

// every substance the kernel can name, for telling "not in this lesson" from "not a substance"
const ALL_FORMULAS = new Map<string, string>(); // ions: by name only
for (const f of Object.keys(SPECIES_ZH)) if (!f.includes('^')) ALL_FORMULAS.set(formulaKey(f), '?' + formulaKey(f));
const ALL_NAMES = new Map<string, string>();
for (const [f, zh] of Object.entries(SOLUTION_ZH)) ALL_NAMES.set(zh, '?' + formulaKey(f));
for (const [f, zh] of Object.entries(SPECIES_ZH)) ALL_NAMES.set(zh, '?' + formulaKey(f));

export interface Reading {
  /** what the phrase points at: point-name runs as sorted point sets (`BD` = `DB`), parts as `#1`,
   *  function values as `F(2)`, substances and elements by their formula (`KMNO4`, `MN`) */
  names: Set<string>;
  /** character bigrams of the rest, taken inside each stretch between two names */
  grams: Set<string>;
  /** kinds of question: why / how / def / num / what / yn / lost */
  intents: Set<string>;
  /** bigrams (and lone characters) once the question words are taken out */
  topics: Set<string>;
  /** the numerals it says */
  nums: Set<string>;
  /** the names that are words of the lexicon (a substance, an element) */
  words: Set<string>;
  /** kinship words said alone in a pedigree lesson: 父母, 孩子 (not names) */
  roles: Set<string>;
  /** the names that are people of the pedigree chart */
  people: Set<string>;
}

/** What a lesson's figures let a phrase name (the entity half of the lexicon). */
interface Entities {
  formulas: Map<string, string>; // upper-cased token -> name
  words: Map<string, string>; // Chinese name -> name
  wordsRe: RegExp | null;
  loose: Set<string>; // names that say nothing by themselves (the variable x)
  own: Set<string> | null; // points, functions, substances and elements of the figures (null: unknown)
  people: Set<string> | null; // ids of the people of a pedigree chart (null: no chart in this lesson)
  numbers: Map<string, string>; // "3" -> "II3" when one person has that number
  hybrids: boolean; // a mol3d lesson: sp3 / sp2 / sp are names
  sexes: Map<string, string>; // person -> male / female / unknown (pedigree)
  unions: { a: string; b: string; kids: string[] }[]; // every couple of the chart
}
const NO_ENTITIES: Entities = {
  formulas: new Map(), words: new Map(), wordsRe: null, loose: new Set(), own: null, people: null, numbers: new Map(), hybrids: false,
  sexes: new Map(), unions: [],
};

/** The people of the chart who are `role` (父母, 妻子, 孩子 …) to `pid`; [] when the chart has none. */
function kinOf(ents: Entities, pid: string, role: string): string[] {
  const sexed = (ids: string[], want: string | undefined): string[] => ids.filter((p) => want === undefined || ents.sexes.get(p) === want).sort();
  if (role === '父母' || role === '父亲' || role === '母亲') {
    const found = ents.unions.filter((u) => u.kids.includes(pid)).flatMap((u) => [u.a, u.b]);
    return sexed(found, ({ 父亲: 'male', 母亲: 'female' } as Record<string, string>)[role]);
  }
  const mine = ents.unions.filter((u) => u.a === pid || u.b === pid);
  if (role === '妻子' || role === '丈夫' || role === '配偶') {
    return sexed(mine.map((u) => (u.a === pid ? u.b : u.a)), ({ 妻子: 'female', 丈夫: 'male' } as Record<string, string>)[role]);
  }
  return sexed(mine.flatMap((u) => u.kids), ({ 儿子: 'male', 女儿: 'female' } as Record<string, string>)[role]);
}

/** Who a role said alone is: the one couple with children (父母), the one father, mother, wife or
 *  husband of the chart. [] when the chart has several or the role is a child's: 孩子 / 儿子 / 女儿
 *  alone are never read as someone (生一个女儿 is nobody on the chart). */
function onlyOf(ents: Entities, role: string): string[] {
  if (!KIN_UNIQUE.includes(role)) return [];
  const parental = role === '父母' || role === '父亲' || role === '母亲';
  const couples = ents.unions.filter((u) => !parental || u.kids.length > 0);
  if (role === '父母') return couples.length === 1 ? [couples[0]!.a, couples[0]!.b].sort() : [];
  const want = role === '父亲' || role === '丈夫' ? 'male' : 'female';
  const found = [...new Set(couples.flatMap((u) => [u.a, u.b]).filter((p) => ents.sexes.get(p) === want))].sort();
  return found.length === 1 ? found : [];
}

/** Is this name something the lesson's figures have? */
function hasName(ents: Entities, name: string): boolean {
  if (ents.own === null || name[0] === '#' || ents.loose.has(name) || ents.own.has(name)) return true;
  if (name.startsWith('g:') || name.startsWith('h:')) return true; // a genotype, an allele, a hybridisation: something the subject has
  if (name[0] === '?') return false;
  if (name.includes('(')) return ents.own.has(name[0]!); // f(2)
  return (name.match(POINT_RE) ?? []).every((p) => ents.own!.has(p));
}

type Slot = (name: string, word?: boolean) => string;

/** The people of a pedigree chart, however they are written, as slots: `II2` for someone on the chart, `?III2` for someone who is not. */
function peopleOf(s: string, ents: Entities, slot: Slot): string {
  const people = ents.people ?? new Set<string>();
  const person = (gen: number, num: string): string => {
    const pid = ROMANS[gen - 1]! + num;
    return slot(people.has(pid) ? pid : '?' + pid, true);
  };
  s = s.replace(PERSON_RE, (_m, roman: string, num: string) => person(ROMANS.indexOf(roman) + 1, num));
  s = s.replace(PERSON_ZH_RE, (_m, gen: string, num: string) => person(zhDigit(gen), String(zhDigit(num))));
  // 三号 alone: the one person of the chart with that number, if there is exactly one
  return s.replace(NUMBER_ZH_RE, (m, num: string) => {
    const pid = ents.numbers.get(String(zhDigit(num)));
    return pid === undefined ? m : slot(pid, true);
  });
}

/** Kinship words of a pedigree lesson (FIX3 §3). After a person (`Ⅱ-2 的父母`, `Ⅱ-2 的妻子的父母`) a role is
 *  looked up on the chart and read as those people, or as a name no branch knows (`?I1.父母`) when the
 *  chart has none. Said alone it is the one such person when the chart has exactly one; otherwise the
 *  word stays in the text in its usual wording (爸爸妈妈 → 父母) and is noted in `roles`. */
function rolesOf(s: string, ents: Entities, slot: Slot, slots: string[], roles: Set<string>): string {
  const people = ents.people ?? new Set<string>();
  const of = (who: string, role: string): string | null => {
    if (who.startsWith('?')) return slot(`${who}.${role}`, true); // kin of someone the chart does not have, or of kin it does not have
    if (!people.has(who)) return null; // not a person's slot (a hybridisation)
    const found = kinOf(ents, who, role);
    return found.length ? found.map((p) => slot(p, true)).join('') : slot(`?${who}.${role}`, true);
  };
  let pos = 0;
  for (;;) {
    // a chain is read from the left: (Ⅱ-2 的妻子) 的父母
    KIN_RE.lastIndex = pos;
    const m = KIN_RE.exec(s);
    if (!m) break;
    const kin = of(slots[m[1]!.charCodeAt(0) - SLOT0]!, ROLE_OF.get(m[2]!)!);
    if (kin === null) {
      pos = m.index + m[1]!.length;
      continue;
    }
    s = s.slice(0, m.index) + kin + s.slice(m.index + m[0].length);
    pos = m.index;
  }
  return s.replace(ROLE_RE, (m) => {
    const role = ROLE_OF.get(m)!;
    const found = onlyOf(ents, role);
    if (found.length) return found.map((p) => slot(p, true)).join('');
    roles.add(role);
    return role;
  });
}

/** Genotypes and alleles as slots, with their case: `g:Aa`, `g:XAXa`, `g:XaY`, `g:a`. */
function genotypesOf(s: string, slot: Slot): string {
  const letter = (size: string, ch: string): string => (size === '大' ? ch.toUpperCase() : ch.toLowerCase());
  const pair = (a: string, b: string): string => (a <= b ? a + b : b + a); // the dominant (upper-case) allele first
  const same = (a: string, b: string): boolean => a.toLowerCase() === b.toLowerCase();
  s = s.replace(GENO_X_ZH_RE, (m, s1: string, c1: string, s2?: string, c2?: string) => {
    const a = letter(s1, c1);
    if (!s2) return slot(`g:X${a}Y`, true);
    const b = letter(s2, c2!);
    return same(a, b) ? slot('g:X' + [...pair(a, b)].join('X'), true) : m;
  });
  s = s.replace(GENO_X_RE, (m, a: string, b?: string) => {
    if (!b) return slot(`g:X${a}Y`, true);
    return same(a, b) ? slot('g:X' + [...pair(a, b)].join('X'), true) : m;
  });
  s = s.replace(GENO_ZH_RE, (_m, s1: string, c1: string, s2?: string, c2?: string) => {
    const a = letter(s1, c1);
    if (!s2) return slot('g:' + a, true);
    const b = letter(s2, c2!);
    return same(a, b) ? slot('g:' + pair(a, b), true) : slot('g:' + a, true) + slot('g:' + b, true);
  });
  return s.replace(GENO_RE, (m, a: string, b: string) => (same(a, b) ? slot('g:' + pair(a, b), true) : m));
}

function read(phrase: string, ents: Entities): Reading {
  const slots: string[] = [];
  const words = new Set<string>(); // the slots that are words of the lexicon
  const roles = new Set<string>(); // the kinship words said alone (pedigree lessons)
  const slot: Slot = (name, word = false) => {
    slots.push(name);
    if (word) words.add(name);
    return String.fromCharCode(SLOT0 + slots.length - 1);
  };
  let s = phrase;
  if (ents.hybrids) {
    // before ³ is read out
    s = s.replace(HYBRID_RE, (m, n?: string, d?: string) =>
      slot('h:sp' + (n ? HYBRID_N[n]! : '') + (m.toLowerCase().includes('d') ? 'd' + (d ? HYBRID_N[d]! : '') : ''), true));
  }
  s = s.split('²').join('的平方').split('³').join('的立方');
  s = s.normalize('NFKC');
  if (ents.people !== null) {
    // before the case is lost
    s = peopleOf(s, ents, slot);
    s = rolesOf(s, ents, slot, slots, roles);
    s = genotypesOf(s, slot);
  }
  s = s.toUpperCase().split('−').join('-').split('′').join("'").split('’').join("'");
  s = s.replace(FUNC_RE, (_m, f: string, prime: string, polarity?: string, digits?: string, neg?: string, zh?: string, x?: string) => {
    if (x) return prime ? '导数' : slot(f + '(X)');
    const arg = digits ? (polarity ?? '').replace('+', '') + digits : (neg ? '-' : '') + zhValue(zh ?? '');
    return slot(`${f}${prime}(${arg})`);
  });
  s = s.replace(PART_RE, (_m, a: string | undefined, b: string | undefined) => '#' + (a ? (CN_PART[a] ?? a) : b));
  if (ents.formulas.size) s = s.replace(TOKEN_RE, (m) => (ents.formulas.has(m) ? slot(ents.formulas.get(m)!, true) : m));
  if (ents.wordsRe) s = s.replace(ents.wordsRe, (m) => slot(ents.words.get(m)!, true));
  s = s.replace(POLARITY_RE, (_m, polarity: string) => (polarity === '-' ? '负' : '正'));
  // the probabilities of a pedigree lesson: 2/3 is said 三分之二
  if (ents.people !== null) s = s.replace(FRACTION_RE, (_m, num: string, den: string) => zhNumber(den) + '分之' + zhNumber(num));
  s = s.replace(DIGITS_RE, (_m, whole: string, frac?: string) => zhNumber(whole) + (frac ? '点' + [...frac].map((c) => ZH[Number(c)]).join('') : ''));
  for (const [from, to] of FOLDS) s = s.split(from).join(to);
  const intents = new Set<string>();
  let bare = s; // the phrase without its question words
  for (const [word, kind] of INTENTS) {
    if (bare.includes(word)) {
      intents.add(kind);
      bare = bare.split(word).join(CUT);
    }
  }
  for (const word of FILLERS) {
    s = s.split(word).join('');
    bare = bare.split(word).join('');
  }
  for (const word of STOPS) bare = bare.split(word).join(CUT);
  for (const ch of CUTS) bare = bare.split(ch).join(CUT);

  const scan = (text: string, names: Set<string>, grams: Set<string>, lone: boolean): void => {
    const stretch = (part: string): void => {
      for (const piece of part.split(CUT)) {
        const seg = piece.replace(NOT_TEXT_RE, '');
        if (lone && seg.length === 1) grams.add(seg); // a topic may be one character standing alone: 配, 算
        for (let i = 0; i + 1 < seg.length; i++) grams.add(seg.slice(i, i + 2));
      }
    };
    let pos = 0;
    for (const m of text.matchAll(NAME_RE)) {
      const at = m.index ?? 0;
      stretch(text.slice(pos, at));
      pos = at + m[0].length;
      if (m[1]) names.add([...new Set(m[1].match(POINT_RE))].sort().join(''));
      else if (m[2]) names.add('#' + m[2]);
      else names.add(slots[m[3]!.charCodeAt(0) - SLOT0]!);
    }
    stretch(text.slice(pos));
  };
  const names = new Set<string>();
  const grams = new Set<string>();
  const topics = new Set<string>();
  scan(s, names, grams, false);
  scan(bare, new Set(), topics, true);
  const nums = new Set(bare.replace(NAME_RE, CUT).match(NUM_RE) ?? []);
  for (const w of [...words]) if (!names.has(w)) words.delete(w);
  const people = new Set<string>();
  if (ents.people) for (const n of names) if (ents.people.has(n)) people.add(n);
  return { names, grams, intents, topics, nums, words, roles, people };
}

/** A phrase read without a lexicon (points, parts, function values; no substances). */
export function readPhrase(phrase: string): Reading {
  return read(phrase, NO_ENTITIES);
}

function shared<T>(a: Set<T>, b: Set<T>): number {
  let n = 0;
  for (const x of a) if (b.has(x)) n++;
  return n;
}

/** Do they share a topic of two characters? */
function sharedPair(a: Set<string>, b: Set<string>): boolean {
  for (const g of a) if (g.length === 2 && b.has(g)) return true;
  return false;
}

function within<T>(a: Set<T>, b: Set<T>): boolean {
  for (const x of a) if (!b.has(x)) return false;
  return true;
}

/** It names something, and only words of the lexicon: no point run, no part, no f(2). */
const worded = (r: Reading): boolean => r.names.size > 0 && r.words.size === r.names.size;

/** It has a topic of two characters (a lone 算 / 做 / 求 says too little to compare). */
function wordy(r: Reading): boolean {
  for (const g of r.topics) if (g.length === 2) return true;
  return false;
}

// ---- stage 1: the question against one trigger phrase ----

/** `foreign`: the question names something the lesson does not have (a point that is not in the
 *  figure, a substance that is not in the equation, a garbled formula). */
function readingScore(q: Reading, t: Reading, foreign = false): number {
  const [qSize, tSize] = [q.names.size + q.grams.size, t.names.size + t.grams.size];
  if (!qSize || !tSize) return 0;
  // asked about the child, the trigger is about Ⅱ-2: two subjects (孩子是 AA 的概率 against Ⅱ-2 是 AA 的概率);
  // or they share question words at most (为什么 … 是 …), or a lone character that says nothing by itself:
  // 比 in 水的沸点为什么比氨气高 against 水的键角为什么比氨气小 (FIX3 §2)
  const subjects = !within(q.roles, t.roles) && !within(t.people, q.people);
  const content = subjects || (wordy(q) && wordy(t) && !sharedPair(q.topics, t.topics)) ? NO_CONTENT : 1;
  const common = shared(q.grams, t.grams);
  const union = q.grams.size + t.grams.size - common;
  const j = union ? common / union : q.names.size && t.names.size ? 1 : 0;
  // every trigger gram is in the question; a trigger that is only a word of the lexicon (稀盐酸) counts
  const inside = common === t.grams.size && (t.grams.size > 0 || worded(t));
  const keyword = 0.6 + (0.4 * tSize) / qSize;
  if (!t.names.size) {
    if (foreign) return content * (0.45 * j);
    if (inside) return content * keyword;
    return content * (q.names.size ? 0.8 * j : j);
  }
  if (!q.names.size) return content * (0.45 * j);
  const same = shared(q.names, t.names);
  const [extra, missing] = [q.names.size - same, t.names.size - same];
  let s = (0.4 * same) / (same + 3 * extra + missing) + 0.6 * j;
  if (!extra && !missing && inside) s = Math.max(s, keyword);
  if (extra && missing) s *= 0.3;
  return content * s;
}

/** Stage-1 score of one trigger phrase against the question, read without a lexicon, 0..1. */
export function triggerScore(question: string, trigger: string): number {
  return readingScore(readPhrase(question), readPhrase(trigger));
}

// ---- the lexicon of a lesson ----

interface FigLike {
  kind?: string;
  pts?: Record<string, unknown> | null;
  curves?: Record<string, unknown> | null;
  terms?: { id: string; tag?: string | null; parts?: { el: string }[] }[];
  inds?: { id: string; sex?: string }[];
  unions?: { a: string; b: string; kids?: string[] | null }[] | null;
  mols?: { id: string; tex?: string; shape?: string; atoms?: { el: string }[] }[];
}

function entitiesOf(figs: Record<string, FigLike>): Entities {
  let formulas = new Map<string, string>();
  let words = new Map<string, string>();
  const loose = new Set<string>();
  const own = new Set<string>();
  let chem = false;
  let hybrids = false;
  let people: Set<string> | null = null;
  const sexes = new Map<string, string>();
  const unions: Entities['unions'] = [];
  const elementNames = new Set(Object.values(ELEMENT_ZH));
  for (const fig of Object.values(figs)) {
    for (const p of Object.keys(fig.pts ?? {})) own.add(p.toUpperCase());
    if (fig.kind === 'plot2d') {
      loose.add('X').add('Y');
      for (const f of Object.keys(fig.curves ?? {})) own.add(f.toUpperCase());
    }
    if (fig.kind === 'pedigree') {
      people ??= new Set<string>();
      for (const ind of fig.inds ?? []) people.add(ind.id);
      for (const ind of fig.inds ?? []) sexes.set(ind.id, ind.sex ?? 'unknown');
      for (const u of fig.unions ?? []) unions.push({ a: u.a, b: u.b, kids: [...(u.kids ?? [])] });
    }
    if (fig.kind === 'mol3d') {
      // the molecules of a structure lesson are named like the substances of an equation: by
      // formula and by the kernel's name (氨气, and 氨 for 氨分子); so are their elements
      chem = hybrids = true;
      for (const mol of fig.mols ?? []) {
        const tex = mol.tex ?? '';
        const formula = tex.startsWith('\\ce{') && tex.endsWith('}') ? tex.slice(4, -1) : mol.id;
        const name = formulaKey(formula);
        if (!formula.includes('^')) formulas.set(name, name); // ions: by name only
        const zh = SPECIES_ZH[formula] ?? MOL_ZH[formula];
        if (zh) {
          words.set(zh, name);
          if (zh.length === 2 && zh[1] === '气' && !elementNames.has(zh[0]!) && !words.has(zh[0]!)) words.set(zh[0]!, name);
        }
        for (const atom of mol.atoms ?? []) {
          const el = atom.el;
          if (!formulas.has(el.toUpperCase())) formulas.set(el.toUpperCase(), el.toUpperCase());
          if (el in ELEMENT_ZH && !words.has(ELEMENT_ZH[el]!)) words.set(ELEMENT_ZH[el]!, el.toUpperCase());
        }
        for (const v of formulaKey(mol.shape ?? '').match(POINT_RE) ?? []) own.add(v); // the V of V 形
      }
    }
    if (fig.kind !== 'chem') continue;
    chem = true;
    for (const term of fig.terms ?? []) {
      const [formula, tag] = [term.id, term.tag ?? null];
      const name = formulaKey(formula);
      formulas.set(name, name);
      if (formula in SPECIES_ZH) words.set(SPECIES_ZH[formula]!, name);
      if (formula in SOLUTION_ZH) {
        words.set(SOLUTION_ZH[formula]!, name);
        // 浓盐酸 is the lesson's HCl(浓), read 浓 + 盐酸; 稀盐酸 is something else
        for (const strength of STRENGTHS) if (strength !== tag) words.set(strength + SOLUTION_ZH[formula]!, strength + name);
      }
      for (const part of term.parts ?? []) {
        const el = part.el;
        if (!formulas.has(el.toUpperCase())) formulas.set(el.toUpperCase(), el.toUpperCase());
        if (el in ELEMENT_ZH && !words.has(ELEMENT_ZH[el]!)) words.set(ELEMENT_ZH[el]!, el.toUpperCase());
      }
    }
  }
  const numbers = new Map<string, string>();
  if (people !== null) {
    const byNum = new Map<string, string[]>();
    for (const pid of people) {
      own.add(pid);
      const num = pid.replace(/^[IVX]+/, '');
      byNum.set(num, [...(byNum.get(num) ?? []), pid]);
    }
    for (const [num, ids] of byNum) if (ids.length === 1) numbers.set(num, ids[0]!);
  }
  if (!chem) return { formulas: new Map(), words: new Map(), wordsRe: null, loose, own, people, numbers, hybrids, sexes, unions };
  for (const name of formulas.values()) own.add(name);
  for (const name of words.values()) own.add(name);
  formulas = new Map([...ALL_FORMULAS, ...formulas]);
  words = new Map([...ALL_NAMES, ...words]);
  // longest first; an element's name is not the element inside 氧化 / 氯气 / 盐酸 / 氨水
  const alts = [...words.keys()]
    .sort((a, b) => b.length - a.length || (a < b ? -1 : a > b ? 1 : 0))
    .map((w) => w.replace(/[.*+?^${}()|[\]\\]/g, '\\$&') + (w.length === 1 && w !== '水' ? '(?![化气酸水])' : ''));
  return { formulas, words, wordsRe: new RegExp(alts.join('|'), 'g'), loose, own, people, numbers, hybrids, sexes, unions };
}

interface Branch {
  qa: Qa;
  triggers: Reading[];
  names: Set<string>; // of the triggers
  topics: Set<string>;
  saidNames: Set<string>; // of the answer
  saidTopics: Set<string>;
  nums: Set<string>; // triggers and answer
  part: string | null; // "#1" when a trigger is that part and nothing else
  clauses: Reading[]; // the answer, clause by clause
  known: Set<string>; // names | saidNames
  roles: Set<string>; // the kinship words its triggers say (pedigree lessons)
}

export interface Lexicon {
  entities: Entities;
  branches: Branch[];
  weights: Map<string, number>;
}

type LessonLike = Pick<Lesson, 'qas'> & { figs?: Lesson['figs'] };

function addAll<T>(into: Set<T>, from: Iterable<T>): void {
  for (const x of from) into.add(x);
}

/** The lexicon of a lesson: its entities, and per branch the notion set of its triggers and answer. */
export function buildLexicon(lesson: LessonLike): Lexicon {
  const entities = entitiesOf((lesson.figs ?? {}) as unknown as Record<string, FigLike>);
  const branches: Branch[] = [];
  for (const qa of lesson.qas) {
    if (qa.id.startsWith('_') || !qa.utts.length) continue;
    const b: Branch = {
      qa, triggers: qa.triggers.map((t) => read(t, entities)), names: new Set(), topics: new Set(),
      saidNames: new Set(), saidTopics: new Set(), nums: new Set(), part: null, clauses: [], known: new Set(), roles: new Set(),
    };
    for (const t of b.triggers) {
      addAll(b.names, t.names);
      addAll(b.topics, t.topics);
      addAll(b.nums, t.nums);
      addAll(b.roles, t.roles);
      const [only] = t.names;
      if (t.names.size === 1 && !t.grams.size && only!.startsWith('#')) b.part = only!;
    }
    for (const utt of qa.utts) {
      for (const clause of utt.say.split(CLAUSE_RE)) {
        const said = read(clause, entities);
        if (said.names.size || said.topics.size) b.clauses.push(said);
        addAll(b.saidNames, said.names);
        addAll(b.saidTopics, said.topics);
        addAll(b.nums, said.nums);
      }
    }
    addAll(b.known, b.names);
    addAll(b.known, b.saidNames);
    branches.push(b);
  }
  const n = branches.length;
  const df = new Map<string, number>();
  for (const b of branches) for (const g of new Set([...b.topics, ...b.saidTopics])) df.set(g, (df.get(g) ?? 0) + 1);
  const weights = new Map<string, number>();
  for (const [g, k] of df) weights.set(g, Math.log((n + 1) / k) / Math.log(n + 1));
  return { entities, branches, weights };
}

// ---- stage 2: the question against a branch's notion set ----

/** 什么意思 / 什么叫 wants a branch that explains the term itself: one of its triggers asks the same
 *  about a topic of the question, or is a bare keyword the question contains. */
function defines(q: Reading, b: Branch): boolean {
  for (const t of b.triggers) {
    if (t.intents.has('def') || t.topics.has('定义')) {
      if (shared(q.topics, t.topics)) return true;
    } else if (!t.intents.size && t.topics.size && within(t.topics, q.topics) && within(t.names, q.names)) {
      return true;
    }
  }
  return false;
}

function notionScore(lex: Lexicon, q: Reading, b: Branch): number {
  const loose = lex.entities.loose;
  const minus = (names: Set<string>): Set<string> => new Set([...names].filter((x) => !loose.has(x)));
  const names = minus(q.names);
  if (!names.size && !q.topics.size) return 0;
  if (!within(names, b.known) || !within(q.nums, b.nums)) return 0;
  // a question about a role (孩子, 父母) or a person of the chart is about that one: a branch whose
  // triggers never ask about them does not answer it, whatever its answer mentions in passing
  if (!within(q.roles, b.roles) || !within(q.people, b.names)) return 0;
  if (!q.topics.size) {
    if (!q.intents.size) return 0; // a name alone is not a question
    const wanted = new Set<string>();
    for (const i of q.intents) addAll(wanted, ANSWERS[i] ?? []);
    for (const t of b.triggers) {
      // a trigger that asks the same kind of thing about just these names
      const own = minus(t.names);
      if (own.size === names.size && within(names, own) && shared(wanted, t.intents) && [...t.topics].every((g) => g.length === 1)) return 1;
    }
    return 0;
  }
  const explain = EXPLAIN.some((i) => q.intents.has(i));
  const said = explain || !names.size ? ANSWER_EXPLAIN : ANSWER_FACT;
  const about = b.triggers.filter((t) => within(names, t.names)); // the triggers about these names together
  let credit = 1;
  if (names.size && !about.length) {
    if (explain) return 0;
    credit = said;
  }
  const pairs = new Set([...q.topics].filter((g) => g.length === 2));
  const weights = [...q.topics].sort().map((g) => [g, lex.weights.get(g) ?? UNKNOWN_WEIGHT] as const);
  let topicTotal = 0;
  for (const [, w] of weights) topicTotal += w;
  const total = NAME_WEIGHT * names.size;
  let topicGot = 0;
  let strong = names.size > 0 && credit === 1;
  for (const [g, w] of weights) {
    if (!b.topics.has(g)) {
      topicGot += b.saidTopics.has(g) ? w * said : 0;
    } else if (g.length === 2) {
      topicGot += w;
      strong = true;
    } else if (about.some((t) => t.topics.has(g) && (names.size > 0 || shared(pairs, t.topics) > 0))) {
      topicGot += w; // a lone character counts in full only next to something else the question says
    } else {
      topicGot += w * said;
    }
  }
  if (!strong && names.size && !explain) {
    // a question of fact: one clause of the answer that has the names and most of the topics states it
    for (const c of b.clauses) {
      let inClause = 0;
      for (const [g, w] of weights) if (c.topics.has(g)) inClause += w;
      if (within(names, c.names) && inClause >= TOPIC_MIN * topicTotal) {
        strong = true;
        break;
      }
    }
  }
  if (topicGot < TOPIC_MIN * topicTotal || !strong) return 0;
  // only a lone character of the question is known here: 比 of 水为什么比氨气稳定 (FIX3 §2)
  if (pairs.size && !sharedPair(pairs, b.topics) && !sharedPair(pairs, b.saidTopics)) return 0;
  if (q.intents.has('def') && !defines(q, b)) return 0;
  return (total * credit + topicGot) / (total + topicTotal);
}

export interface QaMatch {
  /** the branch to play: the best match, `_fallback` when nothing matches, null when the lesson has neither */
  qa: Qa | null;
  /** 0..1: the trigger score, or the notion score when `via` says so */
  score: number;
  hit: boolean;
  /** which rule selected the branch; '' for the fallback */
  via: 'trigger' | 'notion' | 'part' | '';
}

const lexicons = new WeakMap<object, Lexicon>();

/** The lexicon of a lesson, built on first use and kept with the lesson object (which must not be
 *  changed afterwards; lessons are loaded once and never edited). */
export function lexiconOf(lesson: LessonLike): Lexicon {
  let lex = lexicons.get(lesson);
  if (!lex) {
    lex = buildLexicon(lesson);
    lexicons.set(lesson, lex);
  }
  return lex;
}

export function matchQa(lesson: LessonLike, text: string): QaMatch {
  const lex = lexiconOf(lesson);
  const q = read(text, lex.entities);
  const foreign = ![...q.names].every((name) => hasName(lex.entities, name));
  // a keyword trigger does not speak for a substance its branch never mentions (水 against 配十六); a branch
  // that never says a numeral of the question (配五 against 零价) is held to 0.3 of its score
  const texts = lex.branches.map((b) => {
    const alien = foreign || !within(q.words, b.known);
    let s = 0;
    for (const t of b.triggers) s = Math.max(s, readingScore(q, t, alien));
    return s * (within(q.nums, b.nums) ? 1 : NUM_MISS);
  });
  let best: Qa | null = null;
  let score = 0;
  lex.branches.forEach((b, i) => {
    if (texts[i]! > score) [best, score] = [b.qa, texts[i]!];
  });
  if (best && score >= QA_THRESHOLD) return { qa: best, score, hit: true, via: 'trigger' };
  const names = [...q.names].filter((x) => !lex.entities.loose.has(x));
  if (names.length === 1 && q.names.size === 1 && names[0]!.startsWith('#') && (q.grams.size || q.intents.size)) {
    for (const b of lex.branches) {
      if (b.part === names[0] && PART_SCORE >= QA_THRESHOLD) return { qa: b.qa, score: PART_SCORE, hit: true, via: 'part' };
    }
  }
  let top: Branch | null = null;
  let [topRank, topScore, nextRank] = [0, 0, 0];
  lex.branches.forEach((b, i) => {
    const c = notionScore(lex, q, b);
    if (c <= 0) return;
    const rank = c + TEXT_SHARE * texts[i]!;
    if (rank > topRank) [top, topRank, topScore, nextRank] = [b, rank, c, topRank];
    else if (rank > nextRank) nextRank = rank;
  });
  if (top && topScore >= QA_THRESHOLD && topRank - nextRank >= MARGIN) {
    return { qa: (top as Branch).qa, score: topScore, hit: true, via: 'notion' };
  }
  const fallback = lesson.qas.find((x) => x.id === '_fallback' && x.utts.length) ?? null;
  return { qa: fallback, score, hit: false, via: '' };
}
