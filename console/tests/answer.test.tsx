import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { AnswerText, answerMarkdown } from '../src/components/bits';
import type { Citation } from '../src/api/types';

const cite = (id: string, kind: Citation['kind'], ref: string): Citation => ({ id, kind, ref_id: ref }) as Citation;
const cs = [cite('usage:R-1', 'usage', 'R-1'), cite('finding:F-1', 'finding', 'F-1')];
const html = (text: string) => renderToStaticMarkup(<AnswerText text={text} citations={cs} />);

describe('Copilot の答えの Markdown', () => {
  it('引用はリンクの形で持ち、上付きの番号に戻す', () => {
    expect(answerMarkdown('A [cite:usage:R-1]. B [cite:finding:F-1]', cs)).toBe('A[1](#cite-1). B[2](#cite-2)');
    const out = html('A [cite:usage:R-1]');
    expect(out).toContain('<sup class="cite-ref" aria-label="Source 1">1</sup>');
  });
  it('太字・箇条書き・表・コードを描く', () => {
    const out = html('**Twice**\n\n- one\n- two\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\n`record_id`');
    expect(out).toContain('<strong>Twice</strong>');
    expect(out).toMatch(/<ul>\s*<li>one<\/li>/);
    expect(out).toContain('<table>');
    expect(out).toContain('<code>record_id</code>');
  });
  it('1つの改行も改行として出す(記録から作る答えの「•」の行)', () => {
    expect(html('Key facts:\n• one\n• two')).toContain('<br/>');
  });
  it('生の HTML、画像、外へのリンクは描かない(読んだ文に仕込まれたものを踏ませない)', () => {
    const out = html('<b>x</b> ![p](https://evil.example/p.png) [click](https://evil.example)');
    expect(out).not.toContain('<b>');
    expect(out).not.toContain('<img');
    expect(out).not.toContain('<a');
    expect(out).not.toContain('evil.example');
    expect(out).toContain('click');
  });
});
