// Chinese wording of the settings page (docs/V04-ARCH.md §6.2): roles, capabilities, sources and the
// normalised provider error codes (§2.7). One table, so the page and the tests read the same words.
import type { CapEvidence, Capability, ProviderErrorCode, Role, RoleSource } from '@lt/contracts';

export const ROLES: readonly Role[] = ['lesson_writer', 'task', 'answerer', 'vision', 'tts', 'stt', 'align'];

export const ROLE_TEXT: Record<Role, { label: string; hint: string }> = {
  lesson_writer: { label: '备课', hint: '读题、写讲稿和板书脚本（没有手写脚本的题目才用）' },
  task: { label: '备课小任务', hint: '审题抽取、自查这类小活，用便宜的快模型；不选就自动挑小模型，没有就用备课模型' },
  answerer: { label: '临场回答', hint: '学生的问题对不上预备好的问答时，由它现场回答' },
  vision: { label: '读题图', hint: '看懂题目照片里的图形（可选）' },
  tts: { label: '老师的声音', hint: '讲稿和临场回答的配音；不选就用免费的 edge-tts' },
  stt: { label: '听学生说话', hint: '把学生的提问转成文字；不选就用浏览器自带的识别' },
  align: { label: '字幕对时', hint: '给不带字级时间戳的语音对上每个字的时间（只在备课时用）' },
};

/** The capability a model needs to serve each role (V04-ARCH §2.5). */
export const ROLE_CAP: Record<Role, Capability> = {
  lesson_writer: 'chat',
  task: 'chat',
  answerer: 'chat',
  vision: 'vision',
  tts: 'tts',
  stt: 'stt',
  align: 'stt_words',
};

export const CAPS: readonly Capability[] = ['chat', 'vision', 'tts', 'stt', 'stt_words', 'embedding', 'image_gen'];

export const CAP_TEXT: Record<Capability, string> = {
  chat: '对话',
  vision: '看图',
  tts: '语音合成',
  stt: '语音识别',
  stt_words: '字级时间戳',
  embedding: '向量',
  image_gen: '生成图片',
};

export const EVIDENCE_TEXT: Record<CapEvidence, string> = {
  metadata: '能力来自服务商的模型元数据',
  name: '能力是按模型名猜的，可能不准',
  user: '能力是手动改过的',
  none: '能力未知',
};

export const SOURCE_TEXT: Record<RoleSource, string> = {
  settings: '已设置',
  env: '环境变量',
  auto: '自动',
  none: '未设置',
};

export const ERROR_TEXT: Record<ProviderErrorCode, string> = {
  auth: '密钥无效或已过期',
  forbidden: '这个密钥没有用这个模型或这个地区的权限',
  rate_limited: '请求太多，被限流了，稍后再试',
  quota: '额度用完了，请到服务商那里充值或换一个密钥',
  timeout: '服务响应超时',
  unreachable: '连不上这个地址（检查网址、网络或代理）',
  invalid_url: '地址格式不对：要以 http:// 或 https:// 开头，不能带用户名和密码',
  not_found: '连接上没有这个模型',
  bad_request: '请求被拒绝（参数不被接受）',
  context_too_long: '内容太长，超出了模型的上下文',
  server: '服务暂时不可用',
  unsupported: '这个地址不提供模型列表，请手动添加模型',
  refused: '模型拒绝回答',
  invalid_response: '返回的内容格式不对，可能不是这种接口',
  not_configured: '还没有配置模型',
  truncated: '模型的输出到了长度上限，被截断了',
};

/** Chinese text for a status / error code; unknown codes are shown as they are. */
export function errorText(code: string | null | undefined): string {
  if (!code) return '';
  if (code === 'ok') return '正常';
  return (ERROR_TEXT as Record<string, string>)[code] ?? `出错了（${code}）`;
}

export const KIND_TEXT = { anthropic: 'Anthropic 接口', openai: 'OpenAI 兼容接口' } as const;

export function timeText(iso: string | null | undefined): string {
  if (!iso) return '';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '';
  const p = (n: number): string => String(n).padStart(2, '0');
  return `${d.getMonth() + 1}月${d.getDate()}日 ${p(d.getHours())}:${p(d.getMinutes())}`;
}
