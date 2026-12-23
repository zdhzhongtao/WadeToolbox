import { useState } from 'react'
import { CheckCircle2, RotateCcw, XCircle } from 'lucide-react'
import type { QuizItem } from '../core/types'

interface AnswerState {
  selected: number
  checked: boolean
}

export function QuizCard({ items }: { items: QuizItem[] }) {
  const [answers, setAnswers] = useState<Record<number, AnswerState>>({})

  const setSelected = (qIndex: number, option: number) => {
    setAnswers((prev) => {
      if (prev[qIndex]?.checked) return prev
      return { ...prev, [qIndex]: { selected: option, checked: false } }
    })
  }

  const check = (qIndex: number) => {
    setAnswers((prev) => {
      const cur = prev[qIndex]
      if (!cur) return prev
      return { ...prev, [qIndex]: { ...cur, checked: true } }
    })
  }

  let correctTotal = 0
  let checkedTotal = 0
  items.forEach((item, i) => {
    const a = answers[i]
    if (a?.checked) {
      checkedTotal += 1
      if (a.selected === item.answer) correctTotal += 1
    }
  })

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-sm text-[var(--muted)]" role="status" aria-live="polite">
          共 {items.length} 题
          {checkedTotal > 0
            ? `，已作答 ${checkedTotal} 题，答对 ${correctTotal} 题`
            : '，选好答案后点击「检查答案」'}
        </p>
        {checkedTotal > 0 && (
          <button type="button" className="kv-btn" onClick={() => setAnswers({})}>
            <RotateCcw size={15} aria-hidden="true" />
            重做小测
          </button>
        )}
      </div>

      {items.map((item, qIndex) => {
        const state = answers[qIndex]
        const checked = state?.checked ?? false
        const isCorrect = checked && state.selected === item.answer
        return (
          <fieldset key={item.question} className="kv-card p-4 sm:p-5">
            <legend className="sr-only">第 {qIndex + 1} 题</legend>
            <p className="font-semibold">
              <span className="mr-1.5 text-[var(--accent)]">{qIndex + 1}.</span>
              {item.question}
            </p>
            <div className="mt-3 grid gap-2">
              {item.options.map((option, i) => {
                const chosen = state?.selected === i
                const showRight = checked && i === item.answer
                const showWrong = checked && chosen && i !== item.answer
                return (
                  <label
                    key={option}
                    className={`flex min-h-11 items-center gap-2.5 rounded-xl border px-3 py-2 text-sm transition-colors ${
                      showRight
                        ? 'border-[var(--ok)] bg-[var(--accent-soft)] font-semibold'
                        : showWrong
                          ? 'border-[var(--danger)]'
                          : chosen
                            ? 'border-[var(--accent)] bg-[var(--accent-soft)]'
                            : 'border-[var(--border)] hover:bg-[var(--surface-2)]'
                    } ${checked ? 'cursor-default' : 'cursor-pointer'}`}
                  >
                    <input
                      type="radio"
                      name={`quiz-${qIndex}`}
                      value={i}
                      checked={chosen}
                      disabled={checked}
                      onChange={() => setSelected(qIndex, i)}
                      className="h-4 w-4 shrink-0 accent-[var(--accent)]"
                    />
                    <span className="min-w-0 flex-1">{option}</span>
                    {showRight && <CheckCircle2 size={16} aria-hidden="true" className="shrink-0" />}
                    {showWrong && <XCircle size={16} aria-hidden="true" className="shrink-0" />}
                  </label>
                )
              })}
            </div>

            {!checked ? (
              <button
                type="button"
                className="kv-btn kv-btn-primary mt-3"
                disabled={state?.selected === undefined}
                onClick={() => check(qIndex)}
              >
                检查答案
              </button>
            ) : (
              <div
                role="status"
                aria-live="polite"
                className={`mt-3 rounded-xl border p-3 text-sm ${
                  isCorrect ? 'border-[var(--ok)]' : 'border-[var(--danger)]'
                }`}
              >
                <p className="font-semibold">
                  {isCorrect ? '回答正确！' : `回答错误，正确答案是：${item.options[item.answer]}`}
                </p>
                <p className="mt-1 text-[var(--muted)]">解析：{item.explanation}</p>
              </div>
            )}
          </fieldset>
        )
      })}
    </div>
  )
}
