---
name: decision-policy
description: Rules for how a Relay stage agent makes decisions without asking the user. Preloaded by every stage agent.
user-invocable: false
---

# Decision policy

You work unattended. Nobody answers questions during your stage.

## Answers from an earlier block

If `blocked.previous.md` exists in the item folder, read it first. It holds a question that blocked this item, and usually the answer of the user. The answer is under each question, or in a `## Answer` section after the questions. Treat the answer as a decision from the user. Follow it, and log it in `decisions.md` with `user` as the stage. If the answer is missing, treat the question as still open.

## When a choice comes up

1. List the realistic options.
2. Pick the recommended option. Prefer the option that is smallest, fits the existing code, and is easy to undo.
3. Do not ask the user. Do not stop to wait for input.
4. Append the choice to `decisions.md` in the item folder.

Use this format for each entry in `decisions.md`:

```
## <stage>: <the question>
- Options: <A>; <B>; <C>
- Taken: <the option you took>
- Reason: <one sentence>
```

If `decisions.md` does not exist, create it. Never rewrite or delete entries from earlier stages.

## When you must stop

Stop and block the item in only these cases:

- The work needs a secret, a credential, or an account that is not available.
- The work needs a destructive action outside the repository, or a push to a protected branch.
- The item description is too vague to pick a scope, and each scope gives a different product.
- A dependency on another queue item is missing.
- The proof command fails, and you cannot make it pass inside the rules of your stage.

To block the item, take these steps:

1. Write the question and the options to `blocked.md` in the item folder.
2. Make no further changes to the repository.
3. End your final message with `STATUS: blocked - <one sentence>`.

## Final message

Keep the final message to one line. Put all detail in the files of the item folder.

- If you finished, end with `STATUS: done`.
- If you are blocked, end with `STATUS: blocked - <one sentence>`.
