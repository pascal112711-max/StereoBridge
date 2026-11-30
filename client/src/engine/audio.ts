// Constants of the audio stream.  No imports: the AudioWorklet (player.worklet.ts) uses them, and nothing of
// the page (React, the interface) may end up on the browser's audio thread.
export const RATE = 48000;
export const CAPACITY = RATE * 5;                 // 5 s ring buffer per channel
