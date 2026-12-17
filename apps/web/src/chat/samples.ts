// The sample lessons offered under the new-chat composer (they were the home page's sample cards).

// `id` is the lesson prepared by `tutor-prep` (voiced, answered through the session); when the tutor
// service does not have it, the card opens the silent golden fixture instead.
export const DEMOS = [
  { id: 'p01', title: '四棱锥二面角', blurb: '求二面角 B-PC-D 的大小' },
  { id: 'p02', title: '直三棱柱线面角', blurb: '求直线 A₁M 与平面 ABC 所成角的正弦值' },
  { id: 'p03', title: '函数的单调性与最值', blurb: 'f(x)=x³−3x+1 的单调区间和 [−2,2] 上的最值' },
  { id: 'p04', title: '氧化还原配平', blurb: '配平 KMnO₄ 与浓盐酸的反应，画双线桥' },
  { id: 'p05', title: '遗传系谱与患病概率', blurb: '常染色体隐性遗传病：求孩子患病的概率' },
  { id: 'p06', title: '分子的空间结构与键角', blurb: 'CH₄、NH₃、H₂O、CO₂ 的空间结构和键角' },
];

// v0.5 general-tier samples (hand-written, docs/V05-ARCH.md WP5-H). Like the six above, a card opens
// the prepared lesson when the tutor has it, else the silent golden fixture
// (fixtures/golden/p08|p09.lesson.json, compiled by fixtures/tools/build_golden_v05.py).
export const GENERAL_DEMOS = [
  { id: 'p08', title: '等差数列', blurb: '求通项和前 n 项和 · 通用讲法，算式逐步核对' },
  { id: 'p09', title: '一元二次不等式', blurb: '解不等式并在数轴上表示 · 通用讲法，算式逐步核对' },
];

// v0.8 samples (hand-written): an exact plane-geometry figure (plane2d: foot of an altitude, midpoints, the
// circumcircle, right-angle / equal / parallel marks) and a physics problem whose quantities carry units
// (fixtures/golden/p10|p11.lesson.json, compiled by fixtures/tools/build_golden_v08.py / build_golden_p11.py).
export const V08_DEMOS = [
  { id: 'p10', title: '三角形的高与外接圆', blurb: '13-14-15 三角形：高、面积、中位线与外接圆半径 · 平面几何图' },
  { id: 'p11', title: '竖直上抛', blurb: '最大高度、落地时间与离地 15 m 的时刻 · 带单位一步步算，量纲也核对' },
];

/** What happens to a problem none of the templates fits (v0.5): said under the form. */
export const GENERAL_HINT = '模板之外的题也能讲：用通用讲法讲解。';

/** Every sample, in the order the welcome screen shows them. */
export const SAMPLES = [...DEMOS, ...GENERAL_DEMOS, ...V08_DEMOS];
