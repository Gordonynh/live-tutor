// Adapted from DeepTutor (https://github.com/HKUDS/DeepTutor), Apache-2.0; modified for live-tutor.
// Source: web/components/space/learning/ModeSwitch.tsx. Changes: plain React and our CSS tokens (no Tailwind, tooltip
// component or i18next); our stage names and Chinese labels; a mode the server would refuse (learning without an
// outline) is shown disabled with the reason as its title.
//
// WP13-9 (docs/V13-ARCH.md §1.2, §7.2 `ModeSwitch`): the three things a guided-learning conversation can be doing,
// the live one marked. All three are shown: the mode decides which tools the tutor may use, so a student can only
// ask for another one if they can see it exists.
import type { MasteryStage } from '@lt/contracts';
import { STAGES, STAGE_TEXT, stageRefusal } from '../agent/mode';

export interface ModeSwitchProps {
  mode: MasteryStage;
  onSelect: (next: MasteryStage) => void;
  hasOutline: boolean;
  /** a turn is running: its tools were decided when it started */
  disabled?: boolean;
}

export function ModeSwitch({ mode, onSelect, hasOutline, disabled = false }: ModeSwitchProps) {
  return (
    <div className="ln-modes" role="group" aria-label="导学模式" data-testid="mode-switch" data-mode={mode}>
      {STAGES.map((s) => {
        const active = s === mode;
        const refusal = stageRefusal(s, hasOutline);
        return (
          <button
            key={s}
            type="button"
            className={`ln-mode${active ? ' on' : ''}`}
            aria-pressed={active}
            disabled={disabled || active || !!refusal}
            title={disabled ? '等老师这一回合说完再切换' : (refusal ?? STAGE_TEXT[s].hint)}
            onClick={() => !active && onSelect(s)}
            data-stage={s}
          >
            <i aria-hidden="true" />
            {STAGE_TEXT[s].label}
          </button>
        );
      })}
    </div>
  );
}
