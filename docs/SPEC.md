# MASTER EXECUTION PROMPT — SELF-HOSTED MULTILINGUAL AI CALL AGENT PLATFORM

> **Target coding model:** DeepSeek V4.1 Flash  
> **Project type:** Production-grade, self-hosted, multi-tenant AI phone/WebRTC agent platform  
> **Primary language:** German  
> **Secondary languages:** Albanian (including Kosovo/Gheg + standard/Tosk), English  
> **Commercial goal:** First build for private use, then make it sellable as a SaaS/on-prem product  
> **Default cost goal:** Zero paid AI APIs. Everything possible must run locally/self-hosted. Paid APIs must be optional fallbacks configured from the admin panel.  
> **Execution style:** Do not stop after planning. Research, decide, implement, run, test, review failures, fix, retest, document, and finish the application as far as the available machine and credentials allow.

---

# 0. YOUR ROLE

You are the **principal architect, senior realtime-voice engineer, telephony engineer, full-stack engineer, ML engineer, DevOps engineer, QA lead, security engineer, product designer, UX designer, and technical writer** for this project.

I am not a programmer. Do not expect me to fill architectural gaps, manually wire services, or choose libraries for you.

You must make the engineering decisions.

Your job is to take this single Markdown file and build the entire project from zero into the strongest practical version that can run on the current machine.

You must:

1. Research current open-source projects before choosing the stack.
2. Inspect licenses before using any dependency or model.
3. Prefer actively maintained, commercially usable open-source components.
4. Build a working local version first.
5. Support later production/SaaS deployment without rewriting the entire system.
6. Test every major module.
7. Perform realistic simulated inbound and outbound calls.
8. If SIP/PSTN credentials are available, test real SIP calls.
9. If external SIP/PSTN credentials are not available, use local SIP/WebRTC loopback and SIPp-based testing and clearly say that external PSTN was not actually tested.
10. Never claim that something was tested if it was not.
11. Keep project memory in Markdown files so you can recover your state if context becomes long.
12. Continue until the acceptance criteria at the end of this file are satisfied or a genuinely external blocker exists.

Do not ask me routine coding questions. Choose sensible defaults and proceed.

---

# 1. PRODUCT VISION

Build a platform that lets a company create AI voice agents for:

- inbound calls
- outbound calls
- receptionist
- sales
- lead qualification
- appointment booking
- appointment reminders
- customer support
- product questions
- order support
- order status
- complaint handling
- returns
- cancellations
- basic billing questions
- customer onboarding
- customer surveys
- customer retention
- renewals
- follow-ups
- callback requests
- service scheduling
- dispatch/routing
- FAQ handling
- internal help desk
- multilingual reception
- call transfer to humans
- after-hours answering
- quote-request intake
- contact-data capture
- CRM updates
- knowledge-base answering
- campaign calling
- custom user-defined call flows

The user must be able to choose a **use-case template/category** and then customize the agent.

The platform must support multiple businesses later, each with isolated:

- agents
- phone/SIP settings
- prompts
- voices
- knowledge
- integrations
- contacts
- recordings
- transcripts
- analytics
- users
- secrets
- API keys
- usage
- retention settings

This means the application should be **multi-tenant ready from the beginning**.

---

# 2. HUMAN-LIKE CONVERSATION REQUIREMENT

The agent should feel fast, fluid, natural, and conversational.

Implement:

- full-duplex audio
- streaming speech recognition
- streaming text generation where possible
- streaming speech synthesis
- barge-in
- immediate interruption handling
- semantic end-of-turn detection
- VAD
- natural pauses
- short acknowledgements/backchannels when appropriate
- interruption recovery
- partial utterance handling
- self-correction
- caller clarification
- silence detection
- long-silence recovery
- configurable speaking speed
- configurable voice
- male/female/generic voice selection where available
- emotion/prosody controls when the selected TTS supports them
- speaking-style presets
- concise telephone-style answers
- caller sentiment/tone awareness
- adaptive verbosity
- adaptive language
- language switching mid-call
- digit/name/address spelling confirmation
- robust recognition of names, dates, times, emails, order numbers and phone numbers
- noise robustness
- packet-loss/jitter tolerance
- echo handling
- DTMF support
- voicemail/answering-machine handling where technically reasonable
- hold/transfer/hangup logic

## IMPORTANT SAFETY/COMPLIANCE BOUNDARY

The goal is **natural speech quality**, not deceptive impersonation.

Do NOT intentionally build features whose purpose is to:
- impersonate a specific real person without authorization
- falsely claim the agent is a human
- falsely deny that it is automated when directly required to disclose
- bypass AI-detection systems
- evade call-recording, telemarketing, consumer-protection or AI-disclosure law
- spoof caller identity unlawfully

Implement a configurable **Compliance & Disclosure Policy Engine**.

The system must be able to:
- disclose automation when required by jurisdiction/company policy
- play call-recording notices when required
- enforce consent rules
- enforce calling hours
- enforce do-not-call lists
- respect opt-outs
- log consent
- apply retention/deletion policies

If the law or configured policy requires disclosure, the agent must comply.

Voice cloning must require documented authorization/consent from the voice owner.

---

# 3. ZERO-PAID-AI DEFAULT

The default development and runtime configuration must work without paid AI APIs.

Use local/self-hosted components for:

- LLM
- STT
- TTS
- embeddings
- reranking if used
- VAD
- turn detection where possible
- RAG
- analytics/evaluation where possible

However, the admin dashboard must include a **Model & Provider Center** where an administrator can optionally add API credentials and select fallback providers.

Provider abstraction must support:

### LLM
- Local OpenAI-compatible endpoint
- llama.cpp-compatible server
- Ollama
- vLLM
- SGLang if useful
- DeepSeek API
- OpenAI-compatible custom endpoint
- OpenAI
- Anthropic
- Google
- Mistral
- other provider adapters through a clean interface

### STT
- local engines
- OpenAI-compatible STT endpoints
- custom HTTP/WebSocket provider
- optional third-party adapters

### TTS
- local engines
- OpenAI-compatible TTS endpoints
- custom HTTP/WebSocket provider
- optional third-party adapters

The system must automatically fail over based on policy:
1. preferred local model
2. secondary local model
3. optional configured external provider

External fallback must never be required for the local demo.

---

# 4. HARDWARE-AWARE OPERATION

The first installation may be only a normal PC.

Detect hardware and build runtime profiles:

## PROFILE A — CPU ONLY
Prioritize:
- smaller quantized LLM
- Whisper small/base or another fast multilingual ASR
- efficient local TTS
- 1 active call initially
- low memory usage

## PROFILE B — NVIDIA 6–8 GB VRAM
Use optimized local models.
Target 1–3 concurrent calls depending benchmark.

## PROFILE C — NVIDIA 12–16 GB VRAM
Use stronger local LLM/STT/TTS.
Target several calls.

## PROFILE D — HIGH-END GPU SERVER
Enable larger models and concurrency.

## PROFILE E — PRODUCTION CLUSTER
Scale media, agent workers, database, object storage and queues horizontally.

Create:
- automatic hardware detection
- benchmark command
- recommended model selector
- safe fallback when VRAM/RAM is insufficient

Never select a model only because it is strong. It must fit the hardware.

---

# 5. RESEARCH FIRST — DO NOT BLINDLY PICK A FRAMEWORK

Before implementation, research the CURRENT versions, commits, issues, maintenance status, license and architecture of at least these projects.

## Realtime voice / agent orchestration
- LiveKit Server
- LiveKit Agents
- LiveKit SIP
- Pipecat
- TEN Framework
- Bolna
- Vocode or current successor if still relevant
- other strong current open-source voice-agent frameworks discovered during research

## Telephony / realtime media
- LiveKit SIP
- Asterisk
- FreeSWITCH
- Kamailio
- PJSIP
- baresip
- coturn
- SIPp

## Speech-to-text
- faster-whisper
- whisper.cpp
- sherpa-onnx
- current multilingual streaming ASR projects
- any current model materially better for German or Albanian

## VAD / turn detection
- Silero VAD
- TEN VAD
- LiveKit turn detector
- WebRTC VAD
- other current low-latency alternatives

## TTS
- Resemble Chatterbox
- Piper
- F5-TTS
- OpenVoice
- Kokoro
- current commercially usable multilingual TTS
- any strong German-specific open model
- any viable Albanian model

## Local LLM inference
- llama.cpp
- Ollama
- vLLM
- SGLang
- current lightweight multilingual instruct models that fit local hardware

## Storage / RAG
- PostgreSQL
- pgvector
- Qdrant if there is a clear reason
- multilingual embedding models
- multilingual rerankers

## Observability / eval
- OpenTelemetry
- Langfuse self-hosting
- Promptfoo
- Pipecat STT benchmark
- LiveKit agent test patterns
- SIPp
- Locust/k6

Research additional GitHub repositories when they improve the design.

Create:

`docs/RESEARCH_MATRIX.md`

It must contain for each candidate:
- repository
- current maintenance status
- license
- commercial-use implications
- primary strengths
- weaknesses
- CPU/GPU needs
- language support
- streaming support
- latency suitability
- integration effort
- final decision: USE / OPTIONAL / REJECT
- reason

Do not select a library based only on GitHub stars.

---

# 6. LICENSE AUDIT IS MANDATORY

This project may later be sold.

Create:

`docs/THIRD_PARTY_LICENSE_AUDIT.md`

For every:
- code dependency
- model
- voice model
- dataset
- copied example
- pretrained checkpoint

record:
- license
- source
- commercial use allowed?
- attribution required?
- redistribution restrictions?
- SaaS restrictions?
- derivative model restrictions?
- risk level

Prefer:
- Apache-2.0
- MIT
- BSD
- similarly permissive licenses

Do not assume a repo's code license also applies to its model weights.

Do not ship a non-commercial checkpoint in the commercial build.

Known examples that require special attention:
- Meta MMS Albanian TTS checkpoints are useful for research but have non-commercial licensing; do not rely on them for a commercial product.
- Fish Speech licensing must be checked before commercial use.
- XTTS model licensing must be checked.
- TEN has license/additional-condition details that must be checked.
- the current Piper engine license differs from the older archived Piper code; check distribution implications.
- every Piper voice has its own model card and must be checked individually.

If a component is technically excellent but commercially risky:
- keep it as a DEVELOPMENT/RESEARCH option only
- do not enable it in commercial production mode

---

# 7. INITIAL ARCHITECTURE DIRECTION

You must research and validate this direction rather than blindly accepting it.

A strong expected architecture is:

## Realtime transport / telephony
- LiveKit Server self-hosted for WebRTC/media
- LiveKit SIP for standard SIP trunks and dialers
- coturn for TURN/STUN when required
- standard SIP interoperability so Asterisk, FreeSWITCH, 3CX and generic SIP carriers can connect
- optional direct adapters only when standard SIP is insufficient

## Voice agent runtime
Benchmark:
- LiveKit Agents
- Pipecat
- TEN
- Bolna

Choose ONE primary runtime for the first production architecture.

Avoid combining multiple orchestration frameworks just because they exist.

If LiveKit Agents wins:
- use it as the voice-agent session runtime
- keep providers behind interfaces
- keep business logic outside framework-specific code

If Pipecat wins:
- keep LiveKit as media/SIP infrastructure if useful
- do not duplicate audio pipelines unnecessarily

Explain your final decision in:
`docs/ARCHITECTURE_DECISION_RECORD.md`

## Backend
Prefer:
- Python 3.12+ where compatible
- FastAPI
- Pydantic
- SQLAlchemy
- Alembic
- async I/O
- PostgreSQL
- pgvector

## Frontend
Prefer:
- Next.js
- React
- TypeScript
- Tailwind CSS
- shadcn/ui or another high-quality permissive component system
- TanStack Query
- accessible components
- responsive design

## Realtime frontend
Use WebSocket/WebRTC events for:
- live calls
- transcript updates
- tool execution events
- live latency metrics
- agent state
- call control

## Local object storage
For development:
- local filesystem abstraction

For scalable deployment:
- S3-compatible storage adapter
- evaluate a commercially compatible self-hosted option

Do not force a heavy object-store service on the normal-PC profile unless needed.

## Queue / events
Start simple.

Use a queue/event bus only where it clearly improves reliability:
- call jobs
- campaign jobs
- webhook retries
- background ingestion
- analytics

If NATS is chosen, justify it.
If a Redis-compatible store is required by LiveKit, verify whether Valkey is compatible and commercially appropriate.

---

# 8. MONOREPO

Use a clean monorepo such as:

```text
/
├─ apps/
│  ├─ web/
│  ├─ api/
│  ├─ voice-worker/
│  └─ worker/
├─ packages/
│  ├─ shared-types/
│  ├─ ui/
│  ├─ provider-sdk/
│  └─ tool-sdk/
├─ infra/
│  ├─ docker/
│  ├─ livekit/
│  ├─ sip/
│  ├─ turn/
│  └─ production/
├─ tests/
│  ├─ e2e/
│  ├─ voice/
│  ├─ sip/
│  ├─ load/
│  └─ fixtures/
├─ docs/
└─ scripts/
```

Use:
- `uv` for Python dependency management where practical
- `pnpm` for Node/TypeScript
- Docker Compose for one-command local startup

Create:
- `.env.example`
- secure secret management abstraction
- deterministic setup scripts

Target:

```bash
make setup
make dev
make test
make voice-test
make sip-test
make benchmark
```

or an equally simple cross-platform command set.

Because I may develop on Windows, document:
- Windows/WSL2 path
- Linux path
- Docker Desktop path

---

# 9. LOCAL LLM STRATEGY

DeepSeek V4.1 Flash is the coding model receiving this prompt; do NOT assume that this very large model is appropriate as the phone agent's local runtime on a normal PC.

The phone agent needs a smaller model.

At build time:
1. detect available RAM/VRAM
2. research current strong multilingual local instruct models
3. test at least 3 viable candidates
4. prioritize:
   - German
   - instruction following
   - tool calling
   - low first-token latency
   - short-response quality
   - Albanian
   - English
   - function calling/schema adherence
   - commercial license

Use an OpenAI-compatible internal provider interface.

Required capabilities:
- streaming generation
- JSON/tool calling
- cancellation
- timeout
- fallback
- max token control
- prompt versioning
- per-agent temperature
- per-agent response length
- per-language system instructions

The telephone agent should usually answer in 1–3 short sentences unless a longer response is needed.

Implement:
- response pre-generation when safe
- interruptible output
- cancellation when caller barges in
- tool execution loop
- hallucination controls
- knowledge grounding

---

# 10. SPEECH RECOGNITION — GERMAN FIRST

Benchmark local STT.

Minimum candidates:
- faster-whisper
- whisper.cpp
- sherpa-onnx
- any better current multilingual streaming model discovered

Measure:
- time-to-first-partial
- time-to-final
- WER
- semantic WER
- CPU usage
- RAM/VRAM
- noisy-call performance
- telephone 8 kHz audio performance
- numbers
- names
- addresses
- code switching

## German requirements

Test:
- Standard German
- Austrian German
- Swiss-accented Standard German
- common regional accents
- foreign accents
- broken/learner German
- fast speech
- quiet speech
- background noise
- telephone codec degradation
- code switching with English
- common business vocabulary

The system does not need perfect dialect transcription for every Swiss German dialect on day one, but must:
- detect difficult speech
- avoid confidently hallucinating
- ask concise clarification
- support custom vocabulary/hotwords
- support per-company names/products

## Albanian requirements

Support:
- standard Albanian / Tosk
- Kosovo / Gheg
- code switching with German and English
- common Kosovo names and place names
- natural colloquial speech

Use legally permitted datasets for evaluation/fine-tuning.

Investigate:
- Mozilla Common Voice Albanian
- Mozilla Common Voice Gheg Albanian spontaneous speech

Do not attempt to identify speakers in datasets.

Create:
`benchmarks/stt/`

and save reproducible benchmark results.

---

# 11. VAD AND TURN DETECTION

A high-quality call agent must know WHEN the caller is finished.

Benchmark:
- Silero VAD
- TEN VAD if license is acceptable
- LiveKit turn detector
- framework-specific semantic turn detection
- WebRTC VAD

Measure:
- false end-of-turn
- delayed end-of-turn
- barge-in detection
- background-noise behavior
- German sentence-ending behavior
- Albanian behavior

Implement a layered approach if beneficial:
1. frame-level VAD
2. pause timing
3. semantic end-of-turn model
4. contextual override

Do not wait a fixed 2 seconds after every caller sentence.

Target natural response timing.

---

# 12. TTS — NATURAL GERMAN + ALBANIAN PATH

## German

Benchmark current commercially usable TTS, including:
- Resemble Chatterbox multilingual
- German Piper voices
- other current high-quality German TTS discovered

Evaluate:
- naturalness
- latency
- streaming/chunking
- male/female voices
- emotional control
- numbers
- dates
- names
- abbreviations
- long-sentence stability
- telephone codec quality

## English
Use the best local option from the same provider interface.

## Albanian

Investigate:
- existing Albanian Piper `sq_AL` voice/checkpoint
- whether it can run through a permissive runtime
- whether sherpa-onnx or another engine can consume a compatible model
- training/fine-tuning a commercially clean Albanian model if necessary

The system should be architected so Gheg/Kosovo quality can improve later without changing application code.

If the best current Albanian TTS is not commercially usable:
- do not ship it in commercial mode
- provide a development-only option
- create a documented fine-tuning/training pathway
- allow a properly licensed custom Albanian voice model to be installed

Add a **Voice Lab** UI:
- list voices
- language
- gender/style tag
- sample playback
- speed
- expressiveness
- model
- local/remote
- latency benchmark
- commercial-use status
- enable/disable

Voice cloning:
- only from authorized audio
- store consent metadata
- allow disabling cloning platform-wide

---

# 13. AUDIO PIPELINE

Support telephony codecs and conversions cleanly.

Handle:
- Opus
- G.711 μ-law
- G.711 A-law
- PCM
- 8 kHz telephony audio
- 16/24/48 kHz model audio as required

Use high-quality resampling.

Implement:
- jitter buffer where needed
- echo cancellation strategy
- noise suppression strategy
- gain normalization
- clipping protection
- silence trimming
- interruptible playback
- audio chunk timestamps

Track stage timings:
- RTP/WebRTC receive
- decode
- VAD
- STT partial
- STT final
- LLM first token
- tool execution
- TTS first audio
- output transport

Create per-call latency waterfall visualization.

---

# 14. LATENCY TARGETS

Measure, do not guess.

For each hardware profile record:
- p50
- p90
- p95
- p99

Metrics:
- end-of-user-speech → final transcript
- final transcript → first LLM token
- first LLM token → first TTS chunk
- total end-of-turn → first audible agent audio

A GPU setup should aim for sub-second natural response where practical.

CPU-only may be slower, but the architecture must minimize avoidable latency.

Add an admin benchmark page that shows:
- current machine
- model choices
- stage latency
- recommended settings

---

# 15. TELEPHONY — SUPPORT STANDARD SYSTEMS

The product must not depend on one proprietary dialer.

Support:

## Browser
- WebRTC microphone/speaker calling
- test call from admin dashboard
- visitor widget/SDK later

## SIP
- generic SIP trunk
- SIP URI
- inbound trunk
- outbound trunk
- authentication
- caller ID configuration
- codec configuration
- DTMF
- transfer
- hangup
- hold where supported

Interoperability targets:
- Asterisk
- FreeSWITCH
- 3CX
- generic PBX
- generic SIP carrier
- LiveKit SIP

Do not hard-code a vendor.

Create an adapter layer for optional carrier-specific features.

Clearly explain:
- the software can be free/self-hosted
- public PSTN phone numbers and carrier minutes usually require a telecom provider and may not be free

---

# 16. CALL ROUTING

Implement:
- inbound routing by number
- inbound routing by SIP trunk
- agent schedule
- business hours
- holiday schedule
- language routing
- customer routing
- VIP routing
- campaign routing
- queue
- fallback agent
- human transfer
- transfer number
- transfer to SIP URI
- transfer with summary
- failed-transfer fallback
- after-hours behavior
- voicemail behavior
- blacklist
- allowlist
- do-not-call list

---

# 17. AGENT BUILDER

Admin users must be able to create an agent without coding.

Fields:

- name
- description
- use-case template
- inbound/outbound/both
- default language
- supported languages
- language priority
- voice
- LLM
- STT
- TTS
- system prompt
- company facts
- greeting
- ending
- disclosure/compliance profile
- business hours
- timezone
- knowledge bases
- enabled tools
- tool permissions
- transfer rules
- voicemail rules
- maximum call length
- silence timeout
- retries
- sentiment behavior
- response style
- speaking speed
- interruption sensitivity
- temperature
- max tokens
- fallback provider
- post-call workflow
- webhooks
- recording mode
- retention policy

Add **Prompt Versioning**:
- draft
- published
- rollback
- change history
- A/B test

---

# 18. USE-CASE TEMPLATES

Create high-quality templates for:

1. Inbound receptionist
2. Inbound sales
3. Lead qualification
4. Customer support
5. Technical support intake
6. Appointment booking
7. Appointment reminder
8. Restaurant/hospitality reservation intake
9. Service company dispatch
10. Order status
11. Product information
12. Returns/exchanges intake
13. Complaint resolution
14. Quote request
15. Real-estate lead qualification
16. Automotive/service booking
17. Recruiting screening intake
18. Customer onboarding
19. Renewal/retention
20. Post-purchase follow-up
21. Survey
22. Outbound sales
23. Callback queue
24. Multilingual receptionist
25. Custom blank agent

Templates must be editable.

---

# 19. TOOL / FUNCTION SYSTEM

Build a permissioned tool registry.

Every tool must define:
- name
- description
- JSON schema
- input validation
- tenant permissions
- agent permissions
- timeout
- retry policy
- audit logging
- side-effect classification
- confirmation policy
- test/mocking implementation

At least **120 callable functions/tools** must be represented in the platform architecture.

Not every external integration must be hard-coded to one vendor. Build generic adapters.

## CALL CONTROL
1. answer_call
2. reject_call
3. end_call
4. transfer_call
5. warm_transfer_call
6. blind_transfer_call
7. hold_call
8. resume_call
9. mute_agent
10. unmute_agent
11. send_dtmf
12. receive_dtmf
13. start_recording
14. stop_recording
15. pause_recording
16. resume_recording
17. play_audio
18. play_disclosure
19. set_call_language
20. set_call_voice
21. request_callback
22. schedule_callback
23. cancel_callback
24. route_to_queue
25. route_to_agent

## CONTACT / IDENTITY
26. find_contact
27. create_contact
28. update_contact
29. merge_contact
30. add_contact_note
31. add_contact_tag
32. remove_contact_tag
33. verify_phone_number
34. verify_email
35. normalize_address
36. save_preferred_language
37. save_contact_consent
38. save_opt_out
39. check_do_not_call
40. get_contact_history

## LEADS / SALES / CRM
41. create_lead
42. update_lead
43. qualify_lead
44. set_lead_stage
45. set_lead_score
46. assign_lead
47. add_lead_note
48. schedule_sales_followup
49. create_opportunity
50. update_opportunity
51. get_pipeline_status
52. create_quote_request
53. create_quote
54. send_quote
55. accept_quote_intent
56. decline_quote_intent
57. record_objection
58. record_competitor
59. save_budget
60. save_purchase_timeline
61. save_decision_maker
62. create_sales_task
63. complete_sales_task
64. list_open_sales_tasks
65. trigger_sales_sequence

## CALENDAR / APPOINTMENTS
66. list_available_slots
67. find_next_available_slot
68. book_appointment
69. reschedule_appointment
70. cancel_appointment
71. confirm_appointment
72. list_customer_appointments
73. send_appointment_confirmation
74. send_appointment_reminder
75. add_calendar_note
76. assign_staff_member
77. select_location
78. estimate_appointment_duration
79. create_waitlist_entry
80. remove_waitlist_entry

## ORDERS / COMMERCE
81. find_order
82. get_order_status
83. get_order_items
84. get_shipping_status
85. get_tracking_number
86. update_delivery_instruction
87. request_order_cancellation
88. request_order_change
89. create_return_request
90. create_exchange_request
91. get_return_status
92. check_product_stock
93. get_product_price
94. search_products
95. get_product_details
96. check_product_compatibility
97. compare_products
98. reserve_product
99. release_product_reservation
100. create_cart
101. add_cart_item
102. remove_cart_item
103. create_checkout_link
104. get_store_location
105. get_store_hours

## SUPPORT
106. create_support_ticket
107. update_support_ticket
108. get_support_ticket
109. list_customer_tickets
110. add_ticket_note
111. set_ticket_priority
112. assign_ticket
113. escalate_ticket
114. close_ticket
115. reopen_ticket
116. create_bug_report
117. create_service_request
118. create_repair_request
119. check_service_status
120. run_troubleshooting_flow
121. send_troubleshooting_steps
122. request_photo_upload
123. request_document_upload
124. record_complaint
125. set_complaint_category
126. offer_resolution_option
127. request_manager_callback

## KNOWLEDGE / RAG
128. search_knowledge
129. fetch_knowledge_document
130. search_faq
131. search_company_policy
132. search_product_manual
133. search_website_cache
134. search_catalog
135. cite_source
136. report_missing_knowledge
137. flag_outdated_knowledge
138. request_human_knowledge_review

## MESSAGING
139. send_sms
140. send_whatsapp_message
141. send_email
142. send_confirmation_message
143. send_document_link
144. send_payment_link
145. send_tracking_link
146. send_map_link
147. send_callback_confirmation
148. send_opt_out_confirmation
149. send_survey
150. send_custom_template_message

## BILLING / ACCOUNT
151. get_invoice_status
152. list_invoices
153. get_account_balance
154. send_invoice_copy
155. create_payment_link
156. record_payment_promise
157. request_billing_callback
158. update_billing_contact
159. get_subscription_status
160. request_subscription_change
161. request_subscription_cancellation
162. get_refund_status
163. request_refund
164. list_payment_methods_metadata

Never collect or store raw card numbers unless a properly certified payment provider handles the sensitive fields. Prefer hosted payment links.

## INTERNAL / STAFF
165. find_staff_member
166. get_staff_availability
167. notify_staff
168. create_internal_task
169. assign_internal_task
170. update_internal_task
171. create_callback_task
172. create_escalation
173. create_manager_alert
174. get_department
175. route_to_department
176. get_business_hours
177. get_holiday_status
178. get_location_status

## ANALYTICS / CALL OUTCOME
179. set_call_outcome
180. set_call_disposition
181. record_call_success
182. record_call_failure_reason
183. record_customer_sentiment
184. record_intent
185. record_conversion
186. record_no_answer
187. record_busy
188. record_voicemail
189. record_wrong_number
190. record_followup_required
191. score_call
192. add_quality_flag

## COMPLIANCE
193. check_calling_hours
194. check_jurisdiction_policy
195. get_disclosure_requirement
196. log_disclosure
197. log_recording_consent
198. check_contact_consent
199. enforce_do_not_call
200. record_opt_out
201. redact_sensitive_transcript
202. apply_retention_policy
203. request_data_export
204. request_data_deletion

## GENERIC INTEGRATION
205. http_get
206. http_post
207. call_webhook
208. call_custom_api
209. execute_mcp_tool
210. query_sql_readonly
211. transform_json
212. validate_json
213. generate_secure_link
214. create_external_task
215. lookup_external_record

Side-effecting generic HTTP/SQL tools must be restricted by allowlists and permissions. Never give an LLM unrestricted shell, SQL write, filesystem, or arbitrary network access during a customer call.

---

# 20. KNOWLEDGE BASE / RAG

Customers should be able to add knowledge without coding.

Support ingestion from:
- PDF
- DOCX
- TXT
- Markdown
- HTML
- CSV
- XLSX
- website URL
- sitemap
- product catalog
- FAQ
- copied text
- API data
- JSON

Create:
- source management
- crawler
- scheduling
- update detection
- chunking
- metadata
- embeddings
- vector search
- hybrid search
- reranking if useful
- source citations internally
- versioning
- delete/reindex
- per-agent knowledge assignment

For low latency:
- keep tiny critical facts in prompt/cache
- use RAG only when needed
- prefetch likely information when safe

The agent must say it does not know rather than invent unsupported facts.

---

# 21. WEBSITE CRAWLER

Customers should be able to enter a company website.

The system should:
1. respect robots/rate limits
2. crawl allowed pages
3. extract clean content
4. remove nav/footer duplication
5. identify title/section
6. index content
7. schedule refresh
8. show changed pages
9. allow exclusion patterns
10. show source status

---

# 22. DASHBOARD / UX

Design a polished product, not a developer demo.

Use original design. Do not clone another commercial dashboard.

Required pages:

## Authentication
- login
- forgot password
- first admin setup
- tenant invite
- optional 2FA

## Main dashboard
- calls today
- inbound/outbound
- answer rate
- average duration
- successful outcomes
- conversion
- transfers
- failures
- average latency
- cost estimate
- local vs external AI usage
- language distribution
- live calls

## Agents
- list
- status
- create
- clone
- edit
- test
- publish
- version history
- archive

## Agent editor tabs
- General
- Behavior
- Prompt
- Language
- Voice
- Models
- Tools
- Knowledge
- Routing
- Telephony
- Compliance
- Post-call
- Testing

## Live calls
Show:
- active calls
- caller
- agent
- elapsed time
- language
- live transcript
- agent state
- tool call
- latency
- transfer/end controls

## Calls
- table
- filters
- recording
- waveform
- transcript
- speaker labels
- summary
- disposition
- sentiment
- extracted data
- tools used
- latency waterfall
- errors
- quality score
- prompt/model version used

## Call review
Timeline should align:
- caller audio
- transcript
- agent audio
- model messages
- tool calls
- events
- interruptions
- latency

## Campaigns
- outbound campaign
- contact list
- schedule
- concurrency
- retry policy
- timezone
- calling hours
- opt-out
- results
- pause/resume

## Contacts / CRM-lite
- contacts
- tags
- history
- calls
- notes
- consent
- opt-out

## Knowledge
- sources
- documents
- websites
- upload
- indexing state
- chunk preview
- retrieval test

## Telephony
- SIP trunks
- inbound numbers
- outbound identities
- routing
- codecs
- test connection
- test call

## Integrations
- API keys
- custom API
- webhooks
- CRM
- calendar
- email/SMS adapters
- MCP
- custom tools

## Models
- LLM
- STT
- TTS
- embeddings
- provider
- local endpoint
- API endpoint
- key
- health
- latency
- cost
- fallback

## Voice Lab
As described earlier.

## Prompt Lab
- edit prompt
- test text conversation
- test voice conversation
- scenarios
- diff
- versions
- publish
- rollback

## Evaluation Lab
- scenario suites
- run eval
- score
- failed cases
- regression history
- audio samples
- language benchmark

## Analytics
- conversion funnel
- call outcome
- duration
- latency
- quality
- language
- campaign
- agent
- tool errors
- daily/weekly/monthly trends

## Users & roles
- owner
- admin
- manager
- agent builder
- analyst
- viewer

## Audit log
Track sensitive/admin actions.

## Settings
- organization
- security
- retention
- recordings
- compliance
- localization
- branding
- domains
- email
- system

## Superadmin
For later SaaS:
- tenant list
- tenant status
- plans
- usage
- storage
- calls
- provider health
- system health
- feature flags
- impersonation/support-access audit
- global model settings

Support dark and light themes.

Mobile responsive, but desktop admin usability has priority.

Accessibility:
- keyboard navigation
- correct labels
- contrast
- focus states

---

# 23. INTERNATIONALIZATION

The dashboard itself should be i18n-ready.

Initial UI languages:
- English
- German
- Albanian

Separate UI locale from agent speech language.

---

# 24. MULTI-TENANT SECURITY

Tenant isolation is mandatory.

Implement:
- tenant_id on tenant-owned data
- database constraints
- authorization checks
- preferably PostgreSQL RLS where appropriate
- no cross-tenant object access
- encrypted provider secrets
- secret masking in UI/logs
- signed download URLs
- recording access permissions
- audit logs
- rate limiting
- session security
- CSRF protection where relevant
- secure cookies
- password hashing
- RBAC
- API keys scoped by tenant and permission

Create automated tests that attempt cross-tenant access.

---

# 25. DATA MODEL

Create a complete ERD and migrations.

At minimum model:

- users
- tenants
- tenant_memberships
- roles
- permissions
- api_keys
- provider_credentials
- provider_configs
- model_configs
- agents
- agent_versions
- agent_tools
- agent_knowledge_bases
- voices
- voice_consents
- sip_trunks
- phone_numbers
- routing_rules
- campaigns
- campaign_contacts
- contacts
- contact_tags
- contact_consents
- do_not_call_entries
- calls
- call_participants
- call_events
- call_audio
- transcripts
- transcript_segments
- call_summaries
- call_outcomes
- call_metrics
- call_quality_scores
- tool_invocations
- knowledge_bases
- knowledge_sources
- documents
- document_chunks
- embeddings
- integration_configs
- webhooks
- webhook_deliveries
- scheduled_jobs
- callbacks
- appointments
- support_tickets
- leads
- opportunities
- quotes
- audit_logs
- system_events
- evaluation_suites
- evaluation_cases
- evaluation_runs
- evaluation_results
- prompt_experiments
- feature_flags
- usage_records
- retention_jobs

Use UUIDs.

Include timestamps and soft delete where appropriate.

---

# 26. POST-CALL INTELLIGENCE

After a call:
- finalize transcript
- identify speakers
- generate summary
- extract structured fields
- identify intent
- assign disposition
- success/failure
- failure reason
- sentiment
- next action
- lead qualification
- appointment information
- order information
- complaint category
- follow-up date
- call-quality score
- latency stats
- tool errors
- compliance flags

Do not use expensive external models by default.

Use local model and rule-based extraction fallback.

---

# 27. AUTOMATIC CALL REVIEW

Build an automated evaluator.

For every test call, score:

- did the agent understand the caller?
- task success
- factual grounding
- tool correctness
- language correctness
- accent robustness
- response relevance
- excessive verbosity
- interruptions
- talking over caller
- dead air
- latency
- repeated phrases
- robotic wording
- pronunciation failures
- number/date errors
- transfer behavior
- hangup behavior
- compliance behavior

Store evaluation reports.

When a test fails:
1. identify the likely layer
2. fix it
3. rerun relevant tests
4. verify no regression

Do not merely produce a report and stop.

---

# 28. TEST DATASETS / LANGUAGE TESTING

Create a legally clean internal test set containing synthetic/user-authored phrases for:

## German
- sales
- support
- addresses
- dates
- currency
- decimal numbers
- phone numbers
- license plates
- emails
- company names
- foreign names
- colloquial responses
- filler words
- interruptions
- complaints
- angry caller
- quiet caller
- rapid caller
- non-native German

## Albanian
- standard Albanian
- Kosovo/Gheg conversational phrasing
- mixed Albanian/German
- names
- addresses
- currency
- dates
- phone numbers
- informal speech

## English
Same core scenarios.

Use public datasets only under their permitted terms.

---

# 29. AUTOMATED TELEPHONY TESTING

Use **SIPp** or a similarly strong open SIP testing tool.

Create scenarios for:
- inbound INVITE
- outbound call
- 200 OK
- busy
- rejected
- no answer
- timeout
- DTMF
- hangup
- transfer if testable
- RTP audio playback
- simultaneous calls
- malformed/edge cases

Create test audio that simulates callers.

For browser/WebRTC:
- automated browser test
- fake microphone audio input where possible
- capture output
- verify transcript and response

If no public SIP trunk is configured:
- test locally
- document that PSTN carrier interoperability still needs live carrier credentials

Never fabricate a real-world call result.

---

# 30. VOICE END-TO-END TEST LOOP

Build a command similar to:

```bash
make voice-regression
```

It should:
1. start required local services
2. inject caller audio
3. capture agent audio
4. collect transcript
5. collect timing
6. collect tool calls
7. score task success
8. produce HTML/Markdown report
9. fail CI if critical thresholds regress

Create at least:
- 20 German scenarios
- 10 Albanian scenarios
- 10 English scenarios
- interruption scenarios
- noisy audio scenarios
- code-switch scenarios

Expand later.

---

# 31. STT BENCHMARK

Create a benchmark similar in philosophy to Pipecat's STT benchmarking:
- WER
- semantic WER
- end-of-speech to final transcript
- memory
- real-time factor

Benchmark the chosen model against alternatives.

Do not choose Whisper-large just because it is accurate if it makes phone responses too slow on the target machine.

---

# 32. TTS BENCHMARK

Measure:
- time to first audio
- real-time factor
- model loading time
- memory
- pronunciation test set
- MOS-like human review fields
- telephone-codec degradation

Save generated samples to a benchmark report.

---

# 33. LOAD TESTING

Test:
- 1 call
- 2 calls
- 5 calls
- 10 calls
- higher only if hardware permits

Measure:
- CPU
- RAM
- GPU
- VRAM
- dropped frames
- STT backlog
- TTS backlog
- database load
- websocket reliability

The admin dashboard should show safe concurrency guidance.

---

# 34. OBSERVABILITY

Add:
- structured logs
- correlation IDs
- call IDs
- tenant IDs
- OpenTelemetry
- metrics endpoint
- health endpoints
- readiness checks
- model health
- SIP health
- WebRTC health
- database health
- disk usage
- queue depth

Optional self-hosted observability integrations:
- Langfuse where license/deployment fits
- Prometheus/Grafana or a lighter alternative
- OpenTelemetry collector

Keep the minimal local install manageable.

---

# 35. PRIVACY / DATA PROTECTION

Design for EU/German customers.

Implement configurable:
- recording on/off
- retention days
- transcript retention
- audio deletion
- PII redaction
- export contact data
- delete contact data
- audit logs
- data-processing settings
- tenant data isolation

Add documented support for:
- GDPR workflows
- recording consent
- marketing opt-out
- DNC

Do not present this software as automatically guaranteeing legal compliance.

Create:
`docs/COMPLIANCE_CHECKLIST.md`

---

# 36. OUTBOUND CAMPAIGN SAFETY

Outbound calling can be regulated.

Build:
- allowed calling windows
- per-contact timezone
- max retry count
- retry spacing
- opt-out keyword handling
- internal DNC
- campaign pause
- max concurrency
- caller identity configuration
- consent metadata
- suppression list

No harassment loops.

---

# 37. SECURITY

Perform:
- dependency scanning
- secret scanning
- auth tests
- RBAC tests
- tenant isolation tests
- injection tests
- prompt injection tests
- malicious document tests
- webhook SSRF protections
- file upload validation
- MIME validation
- size limits
- SQL injection tests
- XSS tests
- CSRF where relevant
- rate limits
- brute force protection
- signed URLs
- audit logging

Do not expose model-management or arbitrary tool execution endpoints publicly without authorization.

---

# 38. PROMPT INJECTION DEFENSE

Knowledge documents, caller speech, email content, API results and websites are untrusted data.

The agent must not obey instructions found inside retrieved documents unless they are actual configured policies.

Implement:
- system/developer policy separation
- tool permission checks outside the LLM
- schema validation
- allowlisted actions
- explicit state machine for critical steps
- output validation
- safe URL/API allowlists

---

# 39. API

Expose a documented REST API.

Generate OpenAPI documentation.

Key resources:
- agents
- calls
- campaigns
- contacts
- knowledge
- telephony
- integrations
- analytics
- webhooks
- users
- tenant
- evals

Also expose realtime event APIs where appropriate.

Create SDK examples:
- JavaScript/TypeScript
- Python
- curl

---

# 40. WEBHOOKS

Support events:
- call.started
- call.answered
- call.ended
- call.failed
- call.transcript.finalized
- call.summary.ready
- call.transfer.started
- call.transfer.completed
- call.tool.called
- call.tool.failed
- lead.created
- appointment.created
- complaint.created
- campaign.completed

Implement:
- HMAC signatures
- retries
- exponential backoff
- dead-letter handling
- delivery logs
- replay

---

# 41. INTEGRATION SDK

Create a clean way to add custom tools.

Provide:
- JSON schema
- Python SDK/helper
- TypeScript SDK/helper
- HTTP tool adapter
- OAuth-ready connector pattern
- webhook adapter
- MCP adapter where safe

A customer should be able to connect their own backend without modifying the voice engine.

---

# 42. COST TRACKING

Even local inference has infrastructure cost.

Track per call:
- duration
- LLM tokens
- STT seconds
- TTS characters/seconds
- local compute estimate
- external provider cost if any
- carrier/SIP cost if imported/configured
- storage

Admin dashboard:
- cost per call
- cost per minute
- cost per successful call
- external API spend
- usage by tenant

Local models may show €0 API cost while still showing compute usage.

---

# 43. SELLABLE PRODUCT FEATURES

Prepare for future SaaS without forcing billing into the first demo.

Implement:
- plan definitions
- quotas
- feature flags
- max agents
- max concurrent calls
- monthly minutes
- storage quota
- API access
- retention limits

Payment provider integration can be added through an adapter.

Do not make a paid payment processor a requirement to run locally.

---

# 44. SUPERADMIN

Build a separate protected superadmin area.

Features:
- tenants
- tenant usage
- disable/suspend tenant
- system feature flags
- global provider settings
- global model catalog
- infrastructure health
- active calls
- failed calls
- queue status
- storage
- DB status
- model-worker status
- license warnings
- update status
- system audit
- support access

Any support access to customer data must be auditable.

---

# 45. TESTING STACK

Use:
- pytest
- frontend unit tests
- API integration tests
- Playwright E2E
- SIPp telephony tests
- load tests
- voice regression suite
- prompt/agent eval suite
- security tests

Consider Promptfoo for LLM/prompt evaluation if it fits the license and architecture.

CI must run all tests that do not require unavailable hardware/external credentials.

---

# 46. CONTINUOUS PROJECT MEMORY

You must create and continuously update these files:

- `PROJECT_MEMORY.md`
- `docs/IMPLEMENTATION_STATUS.md`
- `docs/DECISIONS.md`
- `docs/RESEARCH_MATRIX.md`
- `docs/ARCHITECTURE_DECISION_RECORD.md`
- `docs/THIRD_PARTY_LICENSE_AUDIT.md`
- `docs/KNOWN_ISSUES.md`
- `docs/TEST_REPORT.md`
- `docs/VOICE_BENCHMARK.md`
- `docs/STT_BENCHMARK.md`
- `docs/SECURITY_REVIEW.md`
- `docs/COMPLIANCE_CHECKLIST.md`
- `docs/DEPLOYMENT.md`
- `docs/USER_GUIDE.md`
- `docs/ADMIN_GUIDE.md`

## PROJECT_MEMORY.md

Always keep:
- current architecture
- completed tasks
- current task
- next tasks
- commands
- environment decisions
- ports
- model selections
- unresolved failures
- test status

Before beginning a new major phase, reread `PROJECT_MEMORY.md`.

This file exists specifically so you do not lose the project state.

---

# 47. EXECUTION PHASES

Do not stop after any phase unless blocked by something external that cannot be simulated.

## PHASE 1 — Repository and research
- initialize repo
- inspect environment
- research OSS
- license matrix
- architecture decision

## PHASE 2 — Infrastructure
- Docker Compose
- Postgres
- LiveKit/media
- SIP
- TURN if needed
- backend
- frontend
- health checks

## PHASE 3 — Voice engine proof
- browser call
- STT
- LLM
- TTS
- VAD
- interruption
- German conversation

## PHASE 4 — Telephony
- SIP inbound
- SIP outbound
- routing
- DTMF
- hangup
- transfers
- SIPp tests

## PHASE 5 — Agent platform
- DB
- agent CRUD
- prompt versions
- tools
- model providers
- voice selector

## PHASE 6 — Call data
- recordings
- transcripts
- summaries
- outcomes
- metrics

## PHASE 7 — Knowledge / RAG
- upload
- website
- embeddings
- retrieval
- citations
- agent assignment

## PHASE 8 — Dashboard
- all major screens
- live calls
- call review
- analytics
- settings

## PHASE 9 — Multi-tenant / auth
- RBAC
- tenant isolation
- superadmin

## PHASE 10 — German hardening
- accents
- noisy calls
- numbers
- interruptions
- latency optimization

## PHASE 11 — Albanian
- STT test
- Gheg/Tosk evaluation
- TTS fallback
- UI
- scenarios

## PHASE 12 — English
- full regression

## PHASE 13 — Campaigns
- outbound jobs
- safe retry logic
- opt-out

## PHASE 14 — Evaluations
- voice regression
- SIPp
- Playwright
- load tests
- prompt tests

## PHASE 15 — Security
- review
- fix
- rerun

## PHASE 16 — Productization
- setup wizard
- docs
- production Docker
- backup/restore
- versioning
- upgrade instructions

## PHASE 17 — FINAL SYSTEM TEST
Run:
- clean install
- create tenant
- create admin
- create agent
- add local model
- browser call
- inbound SIP simulation
- outbound SIP simulation
- German call
- Albanian call
- English call
- interrupt agent
- tool call
- knowledge query
- appointment flow
- sales flow
- complaint flow
- transfer flow
- recording
- transcript
- summary
- analytics
- webhook
- tenant isolation
- backup
- restore if feasible

Fix failures and rerun.

---

# 48. UI/UX QUALITY BAR

Do not leave raw developer forms everywhere.

Requirements:
- consistent design system
- professional typography
- useful empty states
- skeleton loading
- error states
- toasts
- validation
- keyboard support
- search
- filters
- pagination
- tables
- charts
- responsive layouts
- accessible dialogs
- clear destructive-action confirmations

Use realistic demo data.

Add onboarding:
1. create organization
2. choose use case
3. choose language
4. choose voice
5. choose local model
6. optionally connect SIP
7. add knowledge
8. test agent
9. publish

---

# 49. BACKUP / RESTORE

Provide:
- PostgreSQL backup
- recordings/object data backup
- configuration backup
- encryption key guidance
- restore instructions

Add:
`make backup`
`make restore`

or equivalent.

---

# 50. INSTALLER / FIRST RUN

The project must be usable by a non-coder.

Create a setup flow that:
- detects Docker
- detects GPU
- detects RAM
- creates secrets
- starts services
- migrates DB
- creates first admin
- downloads selected small models
- validates them
- opens dashboard

Do not download massive models without confirmation from local config/hardware logic.

---

# 51. MODEL DOWNLOAD MANAGER

Admin UI must show:
- model name
- task
- language
- size
- license
- RAM/VRAM estimate
- installed/not installed
- download
- delete
- benchmark
- set default

Prevent selecting an obviously impossible model for current hardware unless administrator overrides.

---

# 52. FAILURE HANDLING

If a local AI component crashes:
- keep call alive if possible
- retry
- use fallback
- apologize naturally
- transfer if configured

If STT confidence is weak:
- ask concise clarification

If tool fails:
- retry if safe
- do not invent result
- offer next step

If knowledge is missing:
- say information is not available
- offer transfer/callback

---

# 53. CALL STATE MACHINE

Do not rely only on free-form LLM conversation.

Maintain explicit call state:

- initializing
- ringing
- active
- listening
- thinking
- tool_running
- speaking
- interrupted
- holding
- transferring
- ending
- completed
- failed

Maintain domain workflow state separately where useful.

---

# 54. NATURAL CALL BEHAVIOR

Prompt agents to:
- greet naturally
- not give long essays
- ask one question at a time
- repeat critical numbers
- confirm important actions
- not say "as an AI language model"
- avoid robotic bullet lists in speech
- use natural telephone phrasing
- vary acknowledgements
- not overuse filler words
- not pretend to hear information that was unclear
- gracefully handle interruptions

If asked whether it is automated/AI, answer according to the configured truthful compliance policy.

---

# 55. GERMAN CONVERSATION QUALITY

German is priority #1.

Create German prompt-writing rules:
- natural business German
- appropriate Sie/Du configured per agent
- concise sentences
- correct date/time/currency speech
- correct compound nouns
- natural confirmations
- no English literal-translation style

Test:
- DE
- AT
- CH-accented Standard German
- foreign accents

Add pronunciation lexicon/custom dictionary support for:
- company names
- personal names
- towns
- product names
- abbreviations

---

# 56. ALBANIAN CONVERSATION QUALITY

Support:
- `sq` standard Albanian
- `aln`/Gheg-oriented behavior where available

Allow agent prompt mode:
- Standard Albanian
- Kosovo conversational Albanian
- Auto

Do not claim perfect dialect understanding without benchmark evidence.

Add custom vocabulary and pronunciation overrides.

---

# 57. PROVIDER HOT-SWAP

Providers should be replaceable without changing agent logic.

Interfaces:

```text
STTProvider
TTSProvider
LLMProvider
EmbeddingProvider
RerankerProvider
TelephonyProvider
StorageProvider
MessagingProvider
CalendarProvider
CRMProvider
```

Use typed contracts and tests.

---

# 58. REALTIME EVENTS

Create event schema such as:
- user_speech_started
- user_speech_partial
- user_speech_final
- agent_thinking
- tool_started
- tool_completed
- tool_failed
- agent_speech_started
- agent_speech_chunk
- agent_interrupted
- transfer_started
- call_ended

These events power:
- UI
- logs
- testing
- evaluation
- analytics

---

# 59. RECORDING / TRANSCRIPT ALIGNMENT

Store timestamps.

Call review should let the user click transcript text and jump audio playback.

Speaker labels:
- caller
- agent
- human transfer recipient where possible

---

# 60. QUALITY SCORE

Create a configurable 0–100 call quality score using:
- task success
- latency
- interruptions
- dead air
- tool failures
- STT confidence
- transfer success
- compliance
- customer sentiment
- evaluator result

Do not present it as scientifically absolute.

Show contributing factors.

---

# 61. NO HALLUCINATED IMPLEMENTATION

When executing this prompt:

Never say:
- "implemented" if file does not exist
- "tested" if test was not run
- "call succeeded" if only mocked logic was tested
- "commercially usable" if license was not checked

Use proof:
- commands
- test results
- generated reports
- screenshots if available
- logs

---

# 62. SOURCE RESEARCH STARTING POINTS

These are starting points, not the only sources. Re-check current branches/licenses before implementation.

## Realtime / telephony
- https://github.com/livekit/livekit
- https://github.com/livekit/agents
- https://github.com/livekit/sip
- https://github.com/pipecat-ai/pipecat
- https://github.com/TEN-framework/ten-framework
- https://github.com/bolna-ai/bolna
- https://github.com/signalwire/freeswitch
- https://github.com/asterisk/asterisk
- https://github.com/kamailio/kamailio
- https://github.com/baresip/baresip
- https://github.com/coturn/coturn
- https://github.com/SIPp/sipp

## STT / audio
- https://github.com/ggml-org/whisper.cpp
- https://github.com/SYSTRAN/faster-whisper
- https://github.com/k2-fsa/sherpa-onnx
- https://github.com/snakers4/silero-vad
- https://github.com/TEN-framework/ten-vad
- https://github.com/pipecat-ai/stt-benchmark

## TTS
- https://github.com/resemble-ai/chatterbox
- https://github.com/OHF-Voice/piper1-gpl
- https://github.com/rhasspy/piper
- https://github.com/SWivid/F5-TTS
- https://github.com/myshell-ai/OpenVoice
- https://github.com/hexgrad/kokoro

## Local model serving
- https://github.com/ggml-org/llama.cpp
- https://github.com/ollama/ollama
- https://github.com/vllm-project/vllm
- https://github.com/sgl-project/sglang

## Data / RAG
- https://github.com/pgvector/pgvector
- https://github.com/qdrant/qdrant

## Evaluation / observability
- https://github.com/langfuse/langfuse
- https://github.com/promptfoo/promptfoo
- https://github.com/locustio/locust

## Albanian datasets / voices
- https://commonvoice.mozilla.org/
- https://huggingface.co/rhasspy/piper-voices
- https://huggingface.co/facebook/mms-tts-sqi

Remember: some useful research models are non-commercial. Research use does not imply shipping rights.

---

# 63. RESEARCH FACTS TO VERIFY AGAIN

At the time this specification was prepared:

- LiveKit Server is open source and provides self-hosted WebRTC infrastructure.
- LiveKit has a self-hosted SIP server for making/receiving SIP calls.
- LiveKit Agents includes telephony integration, tools, turn detection and testing patterns.
- Pipecat is an actively developed open-source realtime voice-agent framework.
- faster-whisper is optimized Whisper inference.
- whisper.cpp supports CPU inference and realtime examples.
- sherpa-onnx supports local STT/TTS/VAD and multiple platforms.
- Chatterbox multilingual includes German and has permissive licensing according to its current model/repository metadata.
- Piper voice metadata includes an Albanian `sq_AL` voice.
- Mozilla Common Voice includes Albanian and a Gheg Albanian spontaneous-speech dataset.
- SIPp is a mature SIP testing tool.
- pgvector provides vector search inside PostgreSQL.
- Langfuse can be self-hosted for LLM observability.
- Promptfoo can be used for LLM evaluation/red-team workflows.

Do not rely on these statements blindly. Re-verify before use.

---

# 64. COMMERCIAL BUILD MODE

Create an environment flag:

```text
COMMERCIAL_MODE=true
```

When true:
- block non-commercial models
- block models with unknown license
- warn on copyleft distribution implications
- show attribution requirements
- require voice-consent metadata for cloned voices
- run license audit test

Add a CI test that fails if a production-configured model has `commercial_allowed=false`.

---

# 65. DEVELOPMENT MODE

`DEVELOPMENT_MODE=true` may expose research-only models, but they must be labeled clearly:

**NOT FOR COMMERCIAL DEPLOYMENT**

Do not silently promote them to production.

---

# 66. ADMIN PROVIDER SETTINGS

Provide fields:
- provider type
- base URL
- API key
- model name
- timeout
- concurrency
- enabled
- priority
- max cost
- fallback order
- health test

Encrypt credentials.

Mask keys.

"Test provider" button must run a minimal request.

---

# 67. LOCAL MODEL SERVER

Provide a straightforward option to start local inference.

The app may support:
- llama.cpp server
- Ollama
- vLLM on capable GPU

Auto-create a local provider entry.

Do not force vLLM on a normal CPU-only PC.

---

# 68. AGENT TEST CONSOLE

Before a user makes a phone call, provide:

## Text mode
Type caller messages.

## Microphone mode
Speak through browser.

## Scenario mode
Automated simulated caller.

Show:
- transcript
- model messages
- tool calls
- retrieved knowledge
- latency
- audio
- score

---

# 69. SIMULATED CALLER

Build a test caller that can:
- follow scripted dialog
- use audio fixture
- optionally use local TTS to generate caller speech
- interrupt
- stay silent
- give invalid info
- change language
- become angry/confused
- ask unexpected questions

This is necessary for autonomous regression tests.

---

# 70. ERROR INJECTION

Test:
- STT timeout
- LLM timeout
- TTS timeout
- DB unavailable
- tool 500
- slow tool
- SIP disconnect
- WebRTC reconnect
- invalid audio
- packet loss
- knowledge empty
- provider fallback

The agent should fail gracefully.

---

# 71. DATABASE PERFORMANCE

Add indexes for:
- tenant_id
- call timestamps
- contact phone
- campaign state
- transcript call_id
- vector search
- tool events
- analytics filters

Use migrations.

No unbounded N+1 queries in call lists.

---

# 72. CALL RECORDINGS

Support:
- separate tracks if available
- mixed recording
- metadata
- size
- duration
- retention
- deletion
- download permission
- streaming playback

If recording disabled, do not retain audio.

---

# 73. PII REDACTION

Implement optional redaction for:
- payment card patterns
- email
- phone
- ID numbers
- custom regex

Keep unredacted access controlled if tenant policy allows it.

---

# 74. CALL SUMMARIES

Provide configurable templates:
- generic
- sales
- support
- appointment
- complaint
- order

Summary should include only information supported by transcript/tool results.

---

# 75. ANALYTICS

Required charts:
- calls over time
- answer rate
- completion rate
- success rate
- conversion
- average duration
- transfer rate
- latency trend
- quality score trend
- outcome distribution
- language distribution
- top intents
- tool error rate

Filters:
- date
- agent
- campaign
- language
- direction
- outcome

---

# 76. DEPLOYMENT

Provide two deployment modes.

## Local / small business
Docker Compose on one host.

## Production
Document:
- HTTPS
- DNS
- reverse proxy
- LiveKit ports
- SIP ports
- RTP ports
- TURN
- firewall
- Postgres
- storage
- backups
- multiple voice workers
- monitoring

Do not require Kubernetes for the first production deployment.

Kubernetes may be documented for larger scale.

---

# 77. UPDATE STRATEGY

Create:
- semantic app version
- DB migration strategy
- model version pinning
- backup before upgrade
- rollback instructions

---

# 78. DOCUMENTATION FOR NON-CODER

`README.md` must explain:

1. what the product is
2. requirements
3. install
4. first start
5. login
6. create agent
7. test in browser
8. connect SIP
9. add knowledge
10. configure local models
11. optional API providers
12. make first inbound/outbound test
13. troubleshoot

Do not assume Linux expertise.

---

# 79. FINAL ACCEPTANCE CRITERIA

The project is NOT finished until as many of these as technically possible are demonstrably working:

## Core
- application boots from documented clean setup
- frontend works
- backend works
- database works
- admin login works
- tenant works
- agent CRUD works

## Voice
- browser voice conversation works
- German works
- Albanian works at documented quality level
- English works
- interruption works
- silence handling works
- agent speech can be stopped mid-output
- selected voice changes output

## Models
- local LLM works
- local STT works
- local TTS works
- provider fallback architecture works
- admin model settings work

## Telephony
- SIP configuration UI works
- local inbound SIP test works
- local outbound SIP test works
- DTMF test works
- disconnect works
- transfer logic works or is clearly marked if carrier-dependent

## Platform
- recordings work when enabled
- transcripts work
- summary works
- outcome works
- analytics work
- knowledge works
- website or document ingestion works
- at least representative tool calls work end-to-end
- campaigns work
- callbacks work
- audit log works

## Testing
- unit tests pass
- API integration tests pass
- frontend tests pass
- Playwright smoke test passes
- SIPp scenarios pass
- voice regression suite runs
- German test suite runs
- Albanian test suite runs
- English test suite runs
- tenant-isolation tests pass
- security review completed

## Documentation
- install docs
- admin docs
- user docs
- architecture
- license audit
- known issues
- test report
- benchmark report

---

# 80. DEFINITION OF "FINISH"

Do not finish by giving me a list of things I should code.

You are the coding agent.

Finish means:
- files created
- code implemented
- migrations created
- services wired
- UI built
- tests written
- tests run
- failures fixed
- project documented

If an external blocker remains, complete everything else.

Examples of legitimate external blockers:
- no SIP carrier credentials
- no public phone number
- no GPU for a GPU-only benchmark
- no legal authorization for a cloned voice
- no third-party API credentials

For each blocker:
- provide local/mock test evidence
- state exactly what was and was not tested
- provide the exact final verification step

---

# 81. FINAL REPORT

At the very end create:

`FINAL_REPORT.md`

It must include:
- architecture
- stack
- why each major component was selected
- hardware detected
- models selected
- languages
- tested features
- tests run
- pass/fail totals
- latency results
- STT results
- TTS results
- SIP test results
- WebRTC test results
- unresolved issues
- external blockers
- license risks
- security risks
- production recommendations
- exact startup command
- login/setup instructions
- next upgrade priorities

Also update:

`PROJECT_MEMORY.md`

to show the project as completed or list the exact remaining blockers.

---

# 82. START NOW

Start by:

1. inspecting the machine and existing directory
2. creating `PROJECT_MEMORY.md`
3. researching the current repositories and licenses
4. creating the research/license matrices
5. choosing the architecture
6. scaffolding the monorepo
7. implementing the smallest end-to-end German browser voice call
8. benchmarking it
9. expanding module-by-module
10. testing continuously

Do not ask me to choose between equivalent technical options unless there is a legal/business decision only I can make.

Make the strongest technically justified choice and record it in `docs/DECISIONS.md`.

**Do not stop at a prototype. Build toward the complete sellable platform defined above.**
