Approved: Owner, 2026-12-03, chat

# State and enforce the Matrix send limit

Owner described calls to send "messages, to whichever other users / rooms in
matrix" with "adjustable limits, parameterized of course". He approved the
refined context design on 2026-12-03. This independently deployable slice of
#256 adds the parameter before the ask_outside fold.

send_matrix_limit is an explicit nonnegative integer in each inside's runtime
settings, initially 16 in the reviewed installation files and existing child
snapshots. Turn facts state its value and source. An invocation reserves a
slot durably before sending; failures consume it, and retrying the same pending
transaction does not consume another. Excess calls return a tool error and send
nothing. Uncertain delivery retries the same Matrix transaction.

The send_matrix definition and grants stay unchanged. No other tool or context
selection changes in this slice. Ask_outside remains until its separate fold.
