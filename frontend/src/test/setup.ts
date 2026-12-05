import '@testing-library/jest-dom/vitest'
import { cleanup } from '@testing-library/react'
import { afterEach } from 'vitest'

// Each test starts with an empty page and no stored sign-in.
afterEach(() => {
  cleanup()
  sessionStorage.clear()
})
