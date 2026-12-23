import { useState } from 'react'
import { CheckCircle2, Lightbulb, RotateCcw, XCircle } from 'lucide-react'
import type { PredictSpec } from '../core/types'

export function PredictCard({ predict }: { predict: PredictSpec }) {
  const [selected, setSelected] = useState<number | null>(null)
  const [revealed, setRevealed] = useState(false)
  const isCorrect = selected !== null && selected === predict.answer

  return (
    <div className="kv-card p-4 sm:p-5">
      <div className="flex items-start gap-2.5">
        <span
          aria-hidden="true"
          className="mt-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-[var(--accent-soft)] text-[var(--accent-strong)]"
        >
          <Lightbulb size={18} />
        </span>
        <div className="min-w-0 flex-1">
          <h3 className="text-base font-semibold">猜一猜</h3>
          <p className="mt-1 text-[var(--text)]">{predict.prompt}</p>

          <fieldset className="mt-3" disabled={revealed}>
            <legend className="sr-only">选择一个预测</legend>
            <div className="grid gap-2 sm:grid-cols-2">
              {predict.options.map((option, i) => {
                const chosen = selected === i
                const showRight = revealed && i === predict.answer
                const showWrong = revealed && chosen && i !== predict.answer
                return (
                  <label
                    key={option}
                    className={`flex min-h-11 cursor-pointer items-center gap-2.5 rounded-xl border px-3 py-2 text-sm transition-colors ${
                      showRight
                        ? 'border-[var(--ok)] bg-[var(--accent-soft)] font-semibold'
                        : showWrong
                          ? 'border-[var(--danger)]'
                          : chosen
                            ? 'border-[var(--accent)] bg-[var(--accent-soft)]'
                            : 'border-[var(--border)] hover:bg-[var(--surface-2)]'
                    }`}
                  >
                    <input
                      type="radio"
                      name="predict-option"
                      value={i}
                      checked={chosen}
                      onChange={() => setSelected(i)}
                      className="h-4 w-4 shrink-0 accent-[var(--accent)]"
                    />
                    <span className="min-w-0 flex-1">{option}</span>
                    {showRight && <CheckCircle2 size={16} aria-hidden="true" className="shrink-0" />}
                    {showWrong && <XCircle size={16} aria-hidden="true" className="shrink-0" />}
                  </label>
                )
              })}
            </div>
          </fieldset>

          <div className="mt-3 flex flex-wrap items-center gap-2">
            {!revealed ? (
              <button
                type="button"
                className="kv-btn kv-btn-primary"
                disabled={selected === null}
                onClick={() => setRevealed(true)}
              >
                揭晓答案
              </button>
            ) : (
              <button
                type="button"
                className="kv-btn"
                onClick={() => {
                  setRevealed(false)
                  setSelected(null)
                }}
              >
                <RotateCcw size={15} aria-hidden="true" />
                再猜一次
              </button>
            )}
            {revealed && (
              <p
                role="status"
                aria-live="polite"
                className={`text-sm font-semibold ${isCorrect ? 'text-[var(--ok)]' : 'text-[var(--danger)]'}`}
              >
                {isCorrect ? '预测正确！' : '预测不同，看看下面的解释。'}
              </p>
            )}
          </div>

          {revealed && (
            <div className="mt-3 rounded-xl border border-[var(--border)] bg-[var(--surface-2)] p-3 text-sm">
              <p className="font-semibold">正确选项：{predict.options[predict.answer]}</p>
              <p className="mt-1 text-[var(--muted)]">{predict.reveal}</p>
            </div>
          )}
        </div>
      </div>
    </div>
  )
}
