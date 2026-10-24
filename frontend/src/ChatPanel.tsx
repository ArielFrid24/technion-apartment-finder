import { useEffect, useMemo, useRef, useState } from 'react'
import type { FormEvent, KeyboardEvent } from 'react'
import { AgentUnavailable, askAgent } from './api'
import type { AgentAnswer, ChatTurn, FeatureName, ListingPoint, ListingPoints } from './api'
import { describeForm, formatPrice } from './format'
import { t } from './strings'

// The server refuses longer messages; the box says so before sending
const MAX_MESSAGE_CHARS = 1000
const USER_ID_KEY = 'assistant-user-id'

/** One message in the chat as the page shows it. */
interface Message extends ChatTurn {
  answer?: AgentAnswer
}

/**
 * A random id for this browser, kept between visits so a user's conversations can be
 * grouped, and nothing else: it says nothing about who the user is. If the browser does not
 * allow storage (a private window, for example), a new id is used for this visit only.
 */
function browserUserId(): string {
  try {
    const stored = localStorage.getItem(USER_ID_KEY)
    if (stored) return stored
    const made = crypto.randomUUID()
    localStorage.setItem(USER_ID_KEY, made)
    return made
  } catch {
    return crypto.randomUUID()
  }
}

interface Props {
  listings: ListingPoints
  featureNames: FeatureName[]
  /** The listings of the latest answer, to highlight on the map */
  onHighlight: (ids: number[]) => void
  /** A listing in an answer was clicked */
  onSelect: (id: number) => void
}

export default function ChatPanel({ listings, featureNames, onHighlight, onSelect }: Props) {
  // useState with a function runs it only once, when the panel first opens
  const [userId] = useState(browserUserId)
  const [conversationId, setConversationId] = useState(() => crypto.randomUUID())
  const [messages, setMessages] = useState<Message[]>([])
  const [draft, setDraft] = useState('')
  const [waiting, setWaiting] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const pending = useRef<AbortController | null>(null)
  const end = useRef<HTMLDivElement>(null)

  // Each listing's map point by id, to show its price and rooms next to an answer
  const points = useMemo(
    () => new Map(listings.features.map((feature) => [feature.properties.id, feature.properties])),
    [listings],
  )

  // Keep the newest message in view
  useEffect(() => {
    end.current?.scrollIntoView({ block: 'end' })
  }, [messages, waiting])

  // A request still running when the panel closes is cancelled
  useEffect(() => () => pending.current?.abort(), [])

  const tooLong = draft.length - MAX_MESSAGE_CHARS

  async function send(event?: FormEvent) {
    event?.preventDefault()
    const text = draft.trim()
    if (!text || waiting || tooLong > 0) return
    const asked: Message[] = [...messages, { role: 'user', text }]
    setMessages(asked)
    setDraft('')
    setError(null)
    setWaiting(true)
    const controller = new AbortController()
    pending.current = controller
    try {
      const answer = await askAgent(
        {
          user_id: userId,
          conversation_id: conversationId,
          // Only the text of each turn and the listings it showed; the server ignores the rest
          messages: asked.map(({ role, text, listing_ids }) => ({ role, text, listing_ids })),
        },
        controller.signal,
      )
      setMessages([
        ...asked,
        { role: 'assistant', text: answer.text, listing_ids: answer.listing_ids, answer },
      ])
      onHighlight(answer.listing_ids)
    } catch (e) {
      if ((e as Error).name === 'AbortError') return
      // Take the message back into the box, so it can be sent again
      setMessages(messages)
      setDraft(text)
      setError(e instanceof AgentUnavailable && e.message ? e.message : t.chatFailed)
    } finally {
      setWaiting(false)
    }
  }

  function onKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    // Enter sends; Shift+Enter starts a new line
    if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault()
      void send()
    }
  }

  function startOver() {
    pending.current?.abort()
    setMessages([])
    setError(null)
    setWaiting(false)
    setConversationId(crypto.randomUUID())
    onHighlight([])
  }

  return (
    <aside className="chat" aria-label={t.chatTitle}>
      {/* The side panel around it has the tabs and the close button; only "start again" here */}
      {messages.length > 0 && (
        <header className="chat-header">
          <button className="chat-new" onClick={startOver}>
            {t.chatNew}
          </button>
        </header>
      )}

      <div className="chat-messages" aria-live="polite">
        {messages.length === 0 && <p className="chat-intro">{t.chatIntro}</p>}
        {messages.map((message, i) => (
          <div key={i} className={`chat-message chat-${message.role}`}>
            <p>{message.text}</p>
            {message.answer && (
              <AnswerDetails
                answer={message.answer}
                points={points}
                featureNames={featureNames}
                onSelect={onSelect}
              />
            )}
          </div>
        ))}
        {waiting && <p className="chat-waiting">{t.chatThinking}</p>}
        {error && <p className="chat-error">{error}</p>}
        <div ref={end} />
      </div>

      <form className="chat-form" onSubmit={send}>
        <textarea
          value={draft}
          onChange={(event) => setDraft(event.target.value)}
          onKeyDown={onKeyDown}
          placeholder={t.chatPlaceholder}
          rows={2}
          aria-label={t.chatPlaceholder}
        />
        <button type="submit" disabled={waiting || !draft.trim() || tooLong > 0}>
          {t.chatSend}
        </button>
      </form>
      {tooLong > 0 && <p className="chat-error">{t.chatTooLong(tooLong)}</p>}
      <p className="chat-privacy">{t.chatPrivacy}</p>
    </aside>
  )
}

interface DetailsProps {
  answer: AgentAnswer
  points: Map<number, ListingPoint>
  featureNames: FeatureName[]
  onSelect: (id: number) => void
}

/** Under an answer: its listings, how the request was read, and any unchecked numbers. */
function AnswerDetails({ answer, points, featureNames, onSelect }: DetailsProps) {
  return (
    <>
      {answer.listing_ids.length > 0 && (
        <>
          <p className="chat-note">{t.chatShowOnMap(answer.listing_ids.length)}</p>
          <ul className="chat-listings">
            {answer.listing_ids.map((id) => {
              const point = points.get(id)
              return (
                <li key={id}>
                  <button onClick={() => onSelect(id)}>
                    {point?.price != null ? formatPrice(point.price) : t.priceNotStated}
                    {point?.rooms != null && ` · ${t.rooms(point.rooms)}`}
                  </button>
                </li>
              )
            })}
          </ul>
        </>
      )}
      {answer.search_forms.length > 0 && (
        <details className="chat-how">
          <summary>{t.chatHowRead}</summary>
          <ul>
            {answer.search_forms.map((form, i) => (
              <li key={i}>{describeForm(form, featureNames)}</li>
            ))}
          </ul>
        </details>
      )}
      {answer.unchecked_numbers.length > 0 && (
        <p className="chat-warning">{t.chatUnchecked(answer.unchecked_numbers.join(', '))}</p>
      )}
    </>
  )
}
