import { describe, expect, it } from 'vitest'
import { consumeStream, safeLink } from './api'

function stream(blocks: string[]) {
  const chunks = new TextEncoder().encode(blocks.join(''))
  return new ReadableStream<Uint8Array>({
    start(controller) {
      // Split through a multi-byte Chinese character and frame delimiters.
      for (let k = 0; k < chunks.length; k += 3) controller.enqueue(chunks.slice(k, k + 3))
      controller.close()
    },
  })
}

describe('chat event protocol', () => {
  it('reassembles UTF-8, ignores heartbeats and delivers one terminal event', async () => {
    const received: string[] = []
    await consumeStream(
      stream([
        'event: meta\r\ndata: {"request_id":"r1","session_id":"s1"}\r\n\r\n',
        'event: heartbeat\ndata: {"request_id":"r1"}\n\n',
        'event: delta\ndata: {"request_id":"r1","delta":"条目"}\n\n',
        'event: sources\ndata: {"request_id":"r1","sources":[]}\n\n',
        'event: done\ndata: {"request_id":"r1","status":"success"}\n\n',
      ]),
      (event) => {
        received.push(event.delta || event.type)
      },
    )
    expect(received).toEqual(['meta', '条目', 'sources', 'done'])
  })
  it('does not save truncated streams as completed replies', async () => {
    await expect(
      consumeStream(stream(['event: meta\ndata: {"request_id":"r"}\n\n']), () => {}),
    ).rejects.toThrow()
    await expect(
      consumeStream(stream(['event: error\ndata: {"error_code":"CHAT_FAILED"}\n\n']), () => {}),
    ).rejects.toThrow()
  })
  it('rejects protocol changes between messages', async () => {
    await expect(
      consumeStream(
        stream([
          'event: meta\ndata: {"request_id":"a"}\n\n',
          'event: done\ndata: {"request_id":"b"}\n\n',
        ]),
        () => {},
      ),
    ).rejects.toThrow()
  })
  it('does not turn model output into executable links', () => {
    expect(safeLink('https://example.test/manual')).toBe('https://example.test/manual')
    expect(safeLink('javascript:alert(1)')).toBeUndefined()
    expect(safeLink('data:text/html,secret')).toBeUndefined()
  })
})
