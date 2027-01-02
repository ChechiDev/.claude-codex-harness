---
name: security
description: How to write code that handles untrusted input, identity, secrets, files and outside services. For an endpoint, a command, a query, an upload, a log-in, a payment or a call to another system.
---

# Security: how the code is written

Rules for the behaviour that the change adds, alters or makes reachable. The project's own documents win when they say
something else. Old code that it does not reach stays as it is. A rule about something that the project does not have (no web pages, no
accounts, no uploads) does not apply.

## Input

- Everything from outside is untrusted: requests, arguments, files, environment, queues,
  answers of other services, and rows that someone else wrote.
- Parse it once, at the edge, into a type of yours: shape, type, length, range, allowed values.
  Apply the normalization that is documented (spaces, upper case), then validate, and reject
  what does not fit. The inner code receives only that type.
- Decide by a list of what is allowed. A list of what is forbidden only adds to it (known leaked
  passwords), or serves where the possible values have no end.
- Name the fields that this caller may set, and never copy a whole body into a record. What
  belongs to the server (the owner, the role, the price of what they buy) is worked out there.
- Put a limit on size before reading the whole: body, file, list, page, nesting.
- The browser or the client checking something is a courtesy: the server checks it again.

## Text that another program interprets

Keep the data apart from the instructions, with the means of that interpreter.

| Goes to | Write | Never |
|---|---|---|
| SQL | Placeholders of the driver, or the ORM; names of columns and other fragments from a fixed list | An untrusted value inside the text of the query, with `+`, `%`, `format` or an f-string |
| Shell | The program and a list of arguments, without a shell. A value that could start with `-`: after `--` if the program knows it; if not, checked | `shell=True`, a string with a value inside |
| HTML | A template that escapes for the place where the text goes; in `href` and `src`, also a list of allowed schemes; HTML of a user, through a maintained sanitizer with a short list of tags before it is inserted | `innerHTML` and its equivalents with outside text that was not sanitized; a link with the address as it came (`javascript:`) |
| Path | A name of yours; if it has to be theirs, resolve it, links included, and check that it is inside the folder. Where others can write in that folder, open it relative to the folder and without following links: a link can change after the check | Joining a name that came from outside and trusting it |
| Log | Structured fields | Outside text that can add lines |
| Code | A parser of data | `eval`, `exec`, a template written by the user |

```python
# wrong: the value is part of the statement
db.execute(f"SELECT id FROM orders WHERE email = '{email}'")
# right: the driver sends it apart (the mark of the placeholder depends on the driver)
db.execute("SELECT id FROM orders WHERE email = %s", (email,))
```

## Who can do it

- Each entry says who can use it. Closed unless something opens it: a new route without a rule
  is refused.
- Check on the server, in every request, two things: that this identity can do this action, and
  that it can do it on this object (it is theirs, shared with them, public, or their role says
  so). An id that is hard to guess is not a permission.
- Look for the object already limited to those that the caller can reach (for private ones,
  `WHERE id = ? AND owner_id = ?`), so that nobody can forget the second check. One out of reach
  answers as one that does not exist.
- Check before acting, and next to the action; not only in the screen or in a previous step.
- Each process, key and database user has only the permissions it uses.

## Identity and sessions

- Passwords: a slow hash made for them (argon2id, scrypt, bcrypt) from a maintained library.
  Never your own scheme, nor a fast hash.
- Tokens, codes and ids that give access: from the secure random generator of the system
  (`secrets`, `crypto.randomBytes`), with an expiry, and single use when they reset or confirm
  something. Compare secrets in constant time.
- A signed token: fix the algorithm, and check the signature, the expiry and what its protocol
  asks for (the issuer and the audience, if it has them), and that it was given for this use.
  Reading its content is not checking it.
- A session cookie is `HttpOnly`, `Secure` and `SameSite=Lax` or `Strict`; `None` only for a flow
  that comes from another site and needs it. The session gets a new id at log-in and is destroyed
  on the server at log-out.
- With cookies, every request that changes something also needs a defence against requests from
  other sites: a token bound to the session, or a check of `Origin`. A `GET` changes nothing.
- The answer of a failed log-in or reset does not say whether the account exists.

## Secrets and private data

- No secret in code, tests, examples, default values, URLs or messages. It comes from the
  environment or a secret store. If it is missing, what needs it
  (the program, or only that command or that optional part) does not start, and says the name of
  the variable, never its value.
- One that was committed is no longer secret: say so, for somebody to replace it. Deleting the
  line is not enough.
- Log who did what and to which object, by id. Never passwords, tokens, cookies, whole bodies,
  card numbers or personal data.
- Outside, an error says what the user can do and a reference; the detail stays in the log.
- Store and return only the fields that are needed: a list of fields, not the whole record.

## Files

- An upload: limit the size, give it a name of yours and keep it where it cannot be executed. Its
  name and declared type prove nothing: if the format matters, check the content.
- An archive: check each path and link before extracting, and limit the total size and the
  number of entries.
- Read data with formats that are only data (JSON; `yaml.safe_load`). Never `pickle`, nor the
  native serialization of a language, with something from outside. XML, without external
  entities.
- Temporary files: with the function of the system that creates them private.

## Calls to other systems

- If a caller can influence the address: a list of allowed schemes and hosts. Check the address
  that the name resolves to, connect to that one, and check again at each redirect. Private, local
  and metadata addresses, only if the feature is for them. An internal service that your own
  configuration names is not this case.
- A redirect to where the caller says: only paths of your own site or a list.
- Never turn off the check of certificates. Every call has a time limit and a maximum size of
  answer; a stream, a limit for each item and a way to cancel it.
- An incoming notification of another service: authenticate it as that service says; if
  it is signed, check exactly what the signature covers, and its protection against repeated
  messages if it has one. The same one can arrive twice: its effect happens once. They
  can arrive out of order: if it matters, a late one does not undo a newer state (a version or a
  sequence, or ask the service for the current one).

## Abuse of what is allowed

- What costs money, sends messages, or can be guessed (log-in, codes, search, export) has a
  limit by something that the caller cannot change at will: the account, the network address, the
  target that is attacked, or a total for everybody.
- Money, stock, quotas and single-use codes: check and change in one atomic operation (a
  conditional update, a lock in a transaction, a unique key). Two requests at once must not both
  pass.
- What a customer pays, its discounts and the state of an order are worked out on the server from
  its own data. An amount that the caller does choose (a donation, the price of what they sell)
  is checked against the rules of the project. A step checks that the previous one happened.
- When a check cannot be made (an error, a timeout, a missing rule), the action is not done, and
  the error can be told from a plain refusal.

## Safe by default, and dependencies

- Debug mode, open CORS, default accounts, listening on every interface and wide file
  permissions: off unless the configuration turns them on. Never `*` together with credentials.
- Cryptography: the high-level functions of a maintained library. No MD5 nor SHA-1 in a new
  design (HMAC-SHA1 only if a protocol asks for it, as one-time codes do), no ECB, no reused nonce.
- A new dependency: only if it is needed, maintained, with the exact name you meant, and with
  its version fixed as the project does it (a lock file, if it has one). Code that is
  loaded at run time (a plugin, an update, a script of another site) comes only from a source that
  the project decided to trust, and is checked.

## Its tests

The tests of a changed security rule have representative cases of what it allows and of what it
refuses, with data that is not sensitive, in the way the project writes its tests.
