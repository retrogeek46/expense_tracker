# Send bank SMS from Tasker

Messages are queued on the phone and removed only after the server accepts them, so nothing is lost while Tailscale is off.
Sending one twice is harmless.

**In the app:** Settings → API tokens → Create token → *Only submit SMS*. Copy it. This token cannot read anything.

## Task 1: `Queue SMS`

1. **JavaScriptlet**

   ```js
   var body = global('SMSRB') || '', from = global('SMSRF') || 'unknown';
   var secret = /\bOTP\b|one.?time.?pass|verification code|\bCVV\b|password/i.test(body);
   var money = /(?:rs\.?|inr|₹)\s*[\d,]+/i.test(body);
   if (!secret && money) {
     var q = JSON.parse(global('SMSQUEUE') || '[]');
     q.push({ sender: from.slice(0, 40), text: body.slice(0, 2000), received_at: global('TIMES') });
     setGlobal('SMSQUEUE', JSON.stringify(q));
   }
   ```
2. **Perform Task** → `Send SMS`

## Task 2: `Send SMS`

Task properties → Collision Handling → *Abort New Task*.

1. **JavaScriptlet**

   ```js
   var q = JSON.parse(global('SMSQUEUE') || '[]').slice(0, 200);
   var count = q.length;
   var payload = JSON.stringify({ messages: q });
   ```
2. **Stop**, If `%count` `<` `1`
3. **HTTP Request** (tick *Continue Task After Error*)
   - Method `POST`, URL `http://<server>:8080/api/v1/ingest/sms/batch`
   - Headers `Authorization: Bearer <token>` and `Content-Type: application/json`
   - Body `%payload`, Timeout `20`
4. **JavaScriptlet**, If `%http_response_code` `eq` `200`

   ```js
   var all = JSON.parse(global('SMSQUEUE') || '[]');
   setGlobal('SMSQUEUE', JSON.stringify(all.slice(Number(count))));
   ```

## Profiles

- **Event → Phone → Received Text**, type SMS → `Queue SMS`
- **Time**, every 15 minutes → `Send SMS` (clears whatever built up while offline)

Turn off battery optimization for Tasker.

## Check it

Test without the phone:

```sh
curl http://<server>:8080/api/v1/ingest/sms -H "Authorization: Bearer <token>" -H "Content-Type: application/json" \
  -d '{"sender":"VM-HDFCBK-S","text":"Spent Rs.1.00 On HDFC Bank Card 4242 At TEST On 2026-10-05.","received_at":"2026-10-05T10:00:00"}'
```

| Reply | Meaning |
|---|---|
| `transaction` | Recorded; the statement will confirm it later |
| `review` | Not understood, or no account has those last digits: see the Import page |
| `declined`, `reminder`, `bill` | Understood, and not counted as spending |
| `ignored` | OTP, promotion or not a bank; not stored |
| `duplicate` | Already received |

Nothing arriving at all? Some phones deliver bank messages as RCS, which Tasker's SMS event does not see.
