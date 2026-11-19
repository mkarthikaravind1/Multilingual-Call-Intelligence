import { useState, type FormEvent } from 'react'

type ClickToCallFormProps = {
  isCalling: boolean
  onCall: (customerNumber: string) => void
  onCancel: () => void
}

export function ClickToCallForm({ isCalling, onCall, onCancel }: ClickToCallFormProps) {
  const [customerNumber, setCustomerNumber] = useState('')
  const number = customerNumber.trim()

  const submit = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    if (number) {
      onCall(number)
    }
  }

  return (
    <form className="live-call__call-selector live-call__dialer" onSubmit={submit}>
      <label htmlFor="click-to-call-number">Customer's number</label>
      <input
        id="click-to-call-number"
        type="tel"
        autoComplete="off"
        autoFocus
        maxLength={32}
        placeholder="e.g. 98000 00001"
        value={customerNumber}
        disabled={isCalling}
        onChange={(event) => setCustomerNumber(event.target.value)}
      />
      <button type="submit" disabled={isCalling || !number}>
        {isCalling ? 'Calling…' : 'Call customer'}
      </button>
      <button
        type="button"
        className="live-call__secondary-button"
        disabled={isCalling}
        onClick={onCancel}
      >
        Cancel
      </button>
      <p className="live-call__dialer-hint">
        Your phone rings first. Answer it, and the customer is rung next.
      </p>
    </form>
  )
}
