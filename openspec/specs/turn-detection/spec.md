# Turn Detection

## Purpose

When the user pauses while speaking, Drover needs to know whether they have finished their thought or are
only taking a breath. A fast, deterministic text heuristic (no LLM) classifies the Whisper transcript of the
speech so far as complete or incomplete, so the page can keep listening instead of sending a half sentence.

## Requirements

### Requirement: Turn-check endpoint

The system SHALL expose `POST /api/turn-check` taking raw audio bytes (suffix chosen from `Content-Type`
exactly as for transcription) and SHALL respond with JSON containing the transcript as `text` plus the
classification fields `complete` (boolean) and `confidence` (`"high"` or `"low"`).

#### Scenario: Finished sentence

- WHEN the audio transcribes to "Please summarize the open pull requests."
- THEN the response is `{"text": "...", "complete": true, "confidence": "high"}`

#### Scenario: Silence

- WHEN the audio transcribes to an empty string
- THEN the response has `complete` true and `confidence` low

### Requirement: Short commands are always complete

The classifier SHALL treat an utterance as complete with high confidence when its lowercased text, stripped of
punctuation, is in a fixed set of one-line voice controls (for example "stop", "cancel", "approve", "yes",
"no", "mute", "repeat that", "play the news", "show spaces") or matches an option-selection phrase such as
"option two", "number 3", "pick one", "choose three" or "the second one".

#### Scenario: Approval word

- WHEN the transcript is "Approve."
- THEN the result is complete with high confidence, even though it is a single word

#### Scenario: Option selection

- WHEN the transcript is "option two"
- THEN the result is complete with high confidence

### Requirement: Trailing punctuation and unbalanced quoting

For text that is not a known command, the classifier SHALL report incomplete with high confidence when the
text (ignoring trailing closing quotes and brackets) ends in an ellipsis, comma, semicolon, colon, hyphen or
dash, or when it has an odd number of double quotes, more opening than closing parentheses, or more opening
than closing curly double quotes. A trailing `?` or `!` SHALL give complete with high confidence.

#### Scenario: Trailing comma

- WHEN the transcript is "First, check the logs,"
- THEN the result is incomplete with high confidence

#### Scenario: Question

- WHEN the transcript is "What is the status of the build?"
- THEN the result is complete with high confidence

### Requirement: Dangling words and phrases

The classifier SHALL treat a final word from an "always open" set (conjunctions, articles, fillers such as
"and", "but", "because", "the", "um", "uh") as incomplete, with high confidence when there is no terminal
punctuation and low confidence when there is. It SHALL treat a text ending in one of the open phrases ("i
mean", "you know", "what about", "how about", "kind of", "sort of", "as well as", "in order to", "going to",
"want to", "need to", "have to", "trying to", "looking at", "is there anything") the same way.

#### Scenario: Trailing conjunction with a period

- WHEN the transcript is "I looked at the paper and."
- THEN the result is incomplete with low confidence

#### Scenario: Trailing open phrase

- WHEN the transcript is "I'm trying to"
- THEN the result is incomplete with high confidence

### Requirement: Unpunctuated and period-terminated fallbacks

When none of the earlier rules decide, a text ending in a period SHALL be complete with high confidence. For
text with no terminal punctuation, a final word from the "maybe open" set (prepositions, auxiliaries,
pronouns, question words such as "to", "is", "i", "what") SHALL give incomplete with high confidence; text of
more than four words, or beginning with a subordinating word ("if", "when", "while", "although", "because",
"unless", "since", "whenever"), SHALL give incomplete with low confidence; anything else SHALL give complete
with low confidence.

#### Scenario: Period after a maybe-open word

- WHEN the transcript is "I think so."
- THEN the result is complete with high confidence

#### Scenario: Unpunctuated trailing preposition

- WHEN the transcript is "send it to"
- THEN the result is incomplete with high confidence

#### Scenario: Short unpunctuated phrase

- WHEN the transcript is "run the tests"
- THEN the result is complete with low confidence
