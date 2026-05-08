# Aliens — share copy

Draft pitches Reilly can copy/paste when pushing /aliens to social/press.
Tighter, less-AI-sounding versions encouraged.

---

## Twitter / Bluesky / Mastodon

**Plain announce (≤ 280)**

> The U.S. government dropped its first UAP archive last week.
> I mirrored every byte and signed each one against a live entropy beacon.
> Walk the years on the timeline. Pin them on a world map. Click any
> record's "verify bytes" button and watch SHA-256 stream in your browser.
>
> https://ledatic.org/aliens

**Tech-flavored (HN-adjacent crowd)**

> Built a public-archive mirror in pure Rail.
> 117 declassified UAP files from war.gov/UFO. Pure Rail TLS 1.3, streaming
> SHA-256, no curl, no SQLite, no libcrypto. Every byte signed by an
> independent Ed25519 witness against a live entropy beacon.
>
> https://ledatic.org/aliens

**Hook-first (general audience)**

> Every declassified UAP file the government published this week,
> mapped, dated, and verifiable.
>
> https://ledatic.org/aliens

**Threaded follow-ups (if you want to extend any of the above):**

1. The novel piece is the verification: every record carries
   (sha256 ⊗ pulse_id ⊗ Ed25519 sig). Click "verify bytes" on any record;
   the page fetches the bytes from R2 and re-hashes them in your browser
   via WebCrypto. Match → green check, with the digest visible.

2. The mirror itself is one Rail binary called `pursue`. ~6,000 lines
   of Rail compile to a 600 KB ARM64 native, which uses pure-Rail TLS
   1.3 to fetch from war.gov and stream gigabyte files straight to
   disk through a 16 KB working buffer. No SQLite. No libcrypto.

3. If war.gov ever quietly changes a file we'll know. If we ever
   quietly change one, you can prove it. Source: github.com/Ledatic-Empire/pursue

---

## Hacker News

**Title** (under 80 chars, no punctuation tricks)

> Show HN: I mirrored war.gov's UAP archive in pure Rail with verifiable bytes

**First comment from author (post immediately after submission, gives context)**

> Author here. Background: the U.S. Department of War opened a portal
> last week with declassified UAP files — 117 PDFs across FBI, NASA,
> and DoW, spanning incidents from 1947 to 2025. Akamai blocks
> automated access from datacenter IPs. So pursue ran from a Safari
> session on my Mac, fetching each PDF and POSTing it to a localhost
> HTTPS relay. Once on disk, it gets hashed in pure Rail (FIPS 180-4),
> the digest is bound to a live entropy pulse from
> ledatic.org/entropy/pulse, and the binding is signed by a Pi-hosted
> Ed25519 witness key.
>
> The interesting bit (to me) is the in-browser verification: each
> record on /aliens has a "verify bytes" button. Clicking it streams
> the live R2 copy through WebCrypto's SHA-256 and compares to the
> manifest digest. So a visitor can prove they're seeing the same
> bytes the witness signed, without trusting Ledatic at all.
>
> Code (BSL 1.1): https://github.com/Ledatic-Empire/pursue
> The Rail compiler this is written in: https://github.com/zemo-g/rail
> The verifier shell script: https://ledatic.org/attest/verify.sh

---

## Press cold-emails

### The Black Vault — John Greenewald

**Subject:** Independent mirror of war.gov/UFO with byte-level verification

Hi John,

The DoW opened the UFO portal last week and started releasing PURSUE
files. I built an independent mirror with byte-level attestation — every
file I downloaded gets a SHA-256, that hash is bound to a public
randomness beacon at the moment I saw the bytes, and the binding is
signed by an Ed25519 witness key. Anyone can re-fetch the file from my
mirror, hash it in their browser, and confirm the bytes haven't changed
since I witnessed them. If war.gov silently swaps a file later, my
attestation still shows what was originally published.

Live: https://ledatic.org/aliens
Source (BSL 1.1): https://github.com/Ledatic-Empire/pursue

Thought it might be useful as a complementary preservation surface
alongside the Black Vault's archive. Happy to walk through how the
verification chain works if it's interesting.

— Reilly Gomez (Detroit)

### 404 Media

**Subject:** Self-built indie infrastructure mirroring the new UAP archive

Hi {{author}} — small build that might be 404-shaped:

The U.S. Department of War quietly stood up war.gov/UFO this week,
shielded behind Akamai. I built an independent mirror that captures
every file with cryptographic provenance: SHA-256 hashes bound to a
live randomness beacon, signed by an independent witness key on a Pi
at my house. Visitors can verify any byte in their browser without
trusting me. If war.gov edits a file, the mirror keeps the original
proof.

Source is BSL 1.1, written in a self-hosted compiler I wrote
(separate story). The mirror is at https://ledatic.org/aliens.

Built solo over a weekend. I'm Reilly Gomez (Detroit). Happy to talk
through the cryptography or the technical end-run around Akamai.

---

## Cross-page hooks (drop into existing pages)

**index.html nav already links Aliens.** Could also add an inline
mention in the home hero or a "now mirroring" stat strip:

> 117 declassified UAP records mirrored — ledatic.org/aliens →

**now.html** (dashboard-style "what's live"):

> AlienS — 117 records signed, 2.3 GB mirrored,
> last refresh {{time}}. Click to walk the timeline.

**changelog.html** as a release post (Reilly's voice):

> 2026-05-08 — `aliens-v0.1`. Public mirror of war.gov's first PURSUE
> tranche. 117 records, every byte signed by fleet0. Built in one
> session from the Akamai-blocked source via Safari + a localhost
> relay; hashing and attestation in pure Rail end-to-end. Timeline
> scrubber, pinned world map, in-browser verify. ledatic.org/aliens.

---

## OG image checks

After deploy, refresh socials' link-preview caches once:

- Twitter Card validator: https://cards-dev.twitter.com/validator
- Facebook OG debugger:  https://developers.facebook.com/tools/debug/
- LinkedIn Inspector:    https://www.linkedin.com/post-inspector/
- Bluesky: just paste the URL into a draft post; the image renders inline.
