// Copyright 2026 Iblis Lin <iblis@apache.org>
// SPDX-License-Identifier: Apache-2.0
//! The format of the output, and what keeps its timeline equal to the clock.
//!
//! A reader counts bytes to know "how many seconds of sound have I got". If the capture stream goes
//! quiet (the target plays nothing and Windows sends no packet), the count would stall and every
//! later time would be early. When the wait for a packet times out, the helper asks the pacer how
//! many silent frames bring the output back to the clock.

use std::time::Duration;

/// 16 bit little-endian PCM, interleaved.
pub const RATE: u32 = 48_000;
pub const CHANNELS: u16 = 2;
pub const BITS: u16 = 16;
pub const FRAME_BYTES: usize = CHANNELS as usize * BITS as usize / 8;

/// The most silence at once. More is missing only when nothing ran for a while (the computer slept):
/// hours of silence would be gigabytes in one block, and the reader has a clock of its own.
const MOST_AT_ONCE: u64 = RATE as u64 / 2;

#[derive(Default)]
pub struct Pacer {
    /// Frames that the clock counts as done: written, or skipped.
    done: u64,
    padded: u64,
    skipped: u64,
}

impl Pacer {
    /// Record `frames` of the target's sound that went out.
    pub fn wrote(&mut self, frames: usize) {
        self.done += frames as u64;
    }

    /// The number of silent frames to write now, `elapsed` after the stream started, so that the
    /// output has caught up with the clock. Zero when it is already at or ahead of it.
    /// Call it only on an idle tick (no packet arrived), never between two packets.
    pub fn pad_for_idle(&mut self, elapsed: Duration) -> usize {
        let due = (elapsed.as_micros() * RATE as u128 / 1_000_000) as u64;
        let missing = due.saturating_sub(self.done);
        let pad = missing.min(MOST_AT_ONCE);
        self.done += missing;
        self.padded += pad;
        self.skipped += missing - pad;
        pad as usize
    }

    pub fn padded_ms(&self) -> u64 {
        self.padded * 1000 / RATE as u64
    }

    pub fn skipped_ms(&self) -> u64 {
        self.skipped * 1000 / RATE as u64
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const TENTH: Duration = Duration::from_millis(100);

    #[test]
    fn a_quiet_stream_is_filled_up_to_the_clock() {
        let mut p = Pacer::default();
        assert_eq!(p.pad_for_idle(TENTH), 4_800);
        assert_eq!(p.pad_for_idle(TENTH), 0, "the same time is not filled twice");
        assert_eq!((p.padded_ms(), p.skipped_ms()), (100, 0));
    }

    #[test]
    fn the_target_s_sound_counts() {
        let mut p = Pacer::default();
        p.wrote(3_000);
        assert_eq!(p.pad_for_idle(TENTH), 1_800);
        p.wrote(48_000);
        assert_eq!(p.pad_for_idle(TENTH * 2), 0, "ahead of the clock");
    }

    #[test]
    fn a_computer_that_slept_does_not_get_hours_of_silence() {
        let mut p = Pacer::default();
        let night = Duration::from_secs(8 * 3600);
        assert_eq!(p.pad_for_idle(night), 24_000);
        assert_eq!(p.pad_for_idle(night), 0);
        assert_eq!(p.pad_for_idle(night + TENTH), 4_800, "goes on from there");
        assert_eq!(p.skipped_ms(), 8 * 3_600_000 - 500);
    }

    #[test]
    fn a_frame_is_four_bytes() {
        assert_eq!(FRAME_BYTES, 4);
    }
}
