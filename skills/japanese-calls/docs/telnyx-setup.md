# Telnyx SIP setup for GPT-Live calls

GPT-Live places each call itself: OpenAI connects to Telnyx over TLS, authenticates
with the SIP connection's username and password, and exchanges SRTP audio with
Telnyx. The OpenAI API needs only those SIP credentials. No Telnyx API key, Voice
API application, TeXML, or media-streaming service is involved.

Browser rehearsal does not need any of this setup. Do not wait for a number to
rehearse, but do not mistake a browser session for a working Japanese telephone
route.

If the user already has a Telnyx number and SIP connection, do not order another
number or repeat their registration. Check the connection against the steps below.

## Registration and purchasing gate

Confirm that Telnyx accepts the actual applicant, number type, identity
documents, Japanese service address, account tier, and AI-assisted outbound use.
An account, a paid balance, or a submitted number order is not proof of number
approval. Japanese sole-proprietor eligibility must be confirmed for the account;
do not invent corporate information or treat an 開業届 as a corporate registry
extract. Complete identity and fraud checks and accept terms with the human
account owner.

Obtain approval before purchases, payments, number orders, or permission
changes. Search for one Japanese national 050 voice number. Review the actual
recurring and setup fees and wait for regulatory approval. A Telnyx Advanced
Order for unavailable inventory can result in a billable number order.

Do not buy another provider's number or use a verified mobile caller ID as an
implicit fallback. Do not switch accounts, jurisdictions, or number types to
bypass a rejection. Escalate the provider's specific missing requirement to the
user.

## Configure the SIP connection

1. In Telnyx **Voice → SIP Trunking**, use a connection whose outbound calls
   authenticate with SIP credentials. GPT-Live answers Telnyx's digest
   authentication challenge with the connection's username and password. IP
   authentication cannot work, because the calls originate from OpenAI.
2. Require encrypted media (SRTP). GPT-Live requires TLS signaling and SDES-SRTP
   media, and its calls fail on a trunk without them.
3. Keep Opus enabled in the connection's codec list, with PCMU and PCMA as
   narrowband alternatives. OpenAI's API reference requires a trunk that supports
   Opus. OpenAI and Telnyx negotiate the codec for each call.
4. Attach an outbound voice profile that permits Japanese destinations only. Set
   the concurrent-call limit to one and review the daily spend limit and rates
   with the user.
5. Assign the approved number to the connection. Use E.164 formatting. Use the
   number as the caller number in each request and review the connection's
   caller ID override settings.
6. Store the connection's SIP username and password in the user's secret
   manager. The controller sends them to OpenAI in each session-creation request;
   they are never written to the request or work directory.

This skill places outbound calls only. Routing inbound calls to GPT-Live requires
an OpenAI project webhook and a separate user decision; do not change the
number's inbound routing as part of this setup.

The default SIP endpoint is `sips:sip.telnyx.com:5061`. Telnyx also lists regional
signaling hostnames; pass one with `call.ts prepare --provider-url` only when the
user chooses that region.

## Establish the carrier route

Before calling a business, obtain permission to call a number controlled by the
user or a consenting tester. Confirm:

- The destination rings and the intended Japanese caller ID is displayed.
- Both parties can hear and interrupt each other.
- Hangup from either end tears down the call and stops billing.
- An unanswered call reaches voicemail and the controller hangs up without
  leaving a message.
- The account's billing increments and rate deck match the expected destination.

A successful `check` or browser rehearsal does not prove these points. Carrier
and destination rules may differ for 0120, 0800, 0570, and other special numbers.
Verify them separately; never infer reachability from syntactic validity. Check
the actual Japan rate deck rather than the site's generic starting price.

For keypad testing, use an authorized automated menu. Listen for the subsequent
menu to establish that a key was accepted. Do not repeatedly navigate a real
business's menu as a test without permission.

## Investigate a call

Telnyx's **Debugging → SIP Call Flow Tool** in Mission Control shows the SIP
messages, hangup cause, and codec for recent calls. Match calls by time, caller,
and destination with the work directory's `result.json`. GPT-Live's `session_id`
is an OpenAI identifier; it does not appear in Telnyx records.

## Sources

- [GPT-Live telephony and SIP](https://developers.openai.com/api/docs/guides/voice-sip?api=live)
- [Telnyx SIP connection guide](https://sip.telnyx.com/)
- [Telnyx account tiers](https://developers.telnyx.com/docs/account-setup/account-upgrade)
- [Japanese number requirements](https://support.telnyx.com/en/articles/15444978-japan-did-requirements)
- [Outbound profiles and spend limits](https://support.telnyx.com/en/articles/4320411-more-about-outbound-voice-profiles)
- [Advanced number orders](https://support.telnyx.com/en/articles/3562148-requesting-numbers)
- [Telnyx debugging tools](https://support.telnyx.com/en/articles/4304872-telnyx-debugging-tools)
