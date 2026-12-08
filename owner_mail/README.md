# owner_mail

A small loop for talking to a fleet of agents by email. Agents send reports to one mailbox; the owner answers from
Gmail like any other mail; the answer is shown to the agent that wrote the report on its next prompt, and stays there
until the agent says what it did with it.

- `send.py` sends a signed HTML report from the mailbox to itself. It refuses unsigned bodies, attachments over 18 MB
  and anything past a daily cap, and it has no way to address anyone else. Each send is recorded with the signing
  agent's id against the Gmail message id, and the mail carries an `X-Agent-Report` header so the scanner never mistakes
  it for something the owner typed.
- `replies.py scan` reads the mailbox (read-only scope). A message from the owner with `In-Reply-To` is an answer and
  goes to the agent that signed the latest report in the thread. A new message with no `In-Reply-To` is an order: if
  it names an agent id it goes to that agent, otherwise every agent sees it until one runs `take`.
- `hook.py` is a prompt hook that prints the open answers for the current agent. `replies.py ack <id> --did "..."`
  closes one; the `--did` text is required, so there is a record of what each answer turned into.

Run `replies.py scan` every few minutes from a scheduler. Configuration is by environment variable (see `common.py`):
the mailbox address, the two token files and a state directory. Tokens are read from disk and never printed.

    python -m unittest test_owner_mail
