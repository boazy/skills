# Guidelines for writing Pull Request Descriptions

## General Rules

1. *Follow the project's PR standard* for PR structure. Adapt the following rules to match the PR standard.
2. **Lead with what's new.** Say what is added or changed first. Describe existing behavior only when it helps the reader understand the change. Keep it in a separate background paragraph or section, never mixed into the proposal.
3. **Separate the old state from the new state, and use tense carefully.** A reader must never have to guess whether a sentence describes the code before the change or after it.
   - Put the two states under explicit labels, such as "Before this PR" and "After this PR" (or "Previously" and "With this change").
   - Describe the old state in the past tense.
   - Use the plain present tense only for statements that are true both before and after the change, such as general facts about the system.
   - Otherwise qualify the sentence: "Before this PR, X returned…", "With this PR, X returns…".
   - LLM drafts tend to describe everything in the present tense, which mixes the old and new behavior. Check every sentence about behavior for this.
4. **Describe each feature in one place.** Don't scatter different parts of the same change across several sections, and don't repeat what you've already said.

## Definition of done (from ADR-001's Verification list)

- No restating of existing implementation beyond what aids understanding.
- No feature split or repeated across multiple sections.
- Old and new behavior are clearly labeled, and every present-tense sentence is either true both before and after or explicitly qualified.

