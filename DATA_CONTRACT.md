# Telephony Integration Contract: Audio & Metadata Interface

## 1. Call Session Metadata
When a call is initiated, the telephony module assigns a unique `call_id`:
- Format: `CALL_<YYYYMMDD_HHMMSS>_<ASTERISK_UID>`
- Example: `CALL_20261118_092500_1721974.12`

## 2. Audio Stream Specifications
| Parameter | Specification | Note |
|---|---|---|
| Encoding | `pcm_s16le` | 16-bit Signed Linear PCM |
| Sample Rate | `8000 Hz` (or `16000 Hz`) | Native telephony standard |
| Channels | `1` (Mono) | Independent stream per speaker |
| Chunk Interval | `200ms` - `500ms` | Continuous live delivery |
| Delivery Method | WebSocket (`/ws/live`) or Raw Pipe | Zero disk latency |

## 3. Real-Time Packet Payload
```json
{
  "call_id": "CALL_20261118_092500_1721974.12",
  "customer_extension": "1001",
  "executive_extension": "1002",
  "audio_source": "customer",
  "audio_format": "pcm_s16le",
  "sample_rate": 8000,
  "channels": 1,
  "timestamp": 1763447100.125,
  "data": "<raw_pcm_bytes>"
}
```

## 4. Completed Call Artefacts
Once a call hangs up, the complete recording is accessible at:
- **Path:** `telephony/recordings/{call_id}.wav`
- **Format:** Dual-channel mixed WAV
