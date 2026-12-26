// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest'
import { imageMarkdown, imageSource, prepareImage } from './attachments'

const file = (name: string, type: string, size = 10) => new File([new Uint8Array(size)], name, { type })

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('preparing a picture', () => {
  it('leaves a small picture and any GIF as they are', async () => {
    for (const f of [file('a.png', 'image/png'), file('a.gif', 'image/gif', 5 * 1024 * 1024)]) {
      expect(await prepareImage(f)).toEqual({ blob: f, name: f.name })
    }
  })

  it.each([
    ['IMG_1.HEIC', 'image/heic', 10],
    ['IMG_1.jpg', 'image/jpeg', 5 * 1024 * 1024],
  ])('turns %s into a JPEG of at most 2400 px', async (name, type, size) => {
    vi.stubGlobal('createImageBitmap', async () => ({ width: 4000, height: 3000, close() {} }))
    const drawn: number[][] = []
    vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue({
      fillRect() {},
      drawImage: (_: unknown, ...box: number[]) => drawn.push(box),
    } as never)
    vi.spyOn(HTMLCanvasElement.prototype, 'toBlob').mockImplementation((done) => done(new Blob(['j'], { type: 'image/jpeg' })))
    const out = await prepareImage(file(name, type, size))
    expect([out.name, out.blob.type]).toEqual(['IMG_1.jpg', 'image/jpeg'])
    expect(drawn).toEqual([[0, 0, 2400, 1800]])
  })

  it('says so when a picture cannot be read', async () => {
    vi.stubGlobal('createImageBitmap', async () => Promise.reject(new Error('decode')))
    await expect(prepareImage(file('a.heic', 'image/heic'))).rejects.toThrow('could not be read')
  })
})

describe('paths', () => {
  it('writes links relative to the note and reads them back', () => {
    const md = imageMarkdown('Notes/Sub/n.md', 'Notes/Sub/Attachments/a (1) #2.png')
    expect(md).toBe('![a (1) #2](Attachments/a%20%281%29%20%232.png)')
    expect(imageSource('Notes/Sub/n.md', md.slice(md.indexOf('](') + 2, -1)).url).toBe(
      '/app/v1/attachments/Notes/Sub/Attachments/a%20(1)%20%232.png',
    )
    expect(imageMarkdown('n.md', 'Attachments/p.png')).toBe('![p](Attachments/p.png)')
  })

  it('serves no other file and nothing outside the vault', () => {
    for (const target of ['../../x.png', 'a.svg', 'data:image/png;base64,AA', 'javascript:alert(1)']) {
      expect(imageSource('Notes/n.md', target)).toEqual({ url: null })
    }
  })
})
