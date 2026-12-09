# Semantic cache threshold sweep (nomic-embed-text)

100 pairs: 50 paraphrases, 40 hard negatives, 10 unrelated. Embedded 152 prompts in 1085 ms (7.1 ms each).
Savings priced as gemini-flash, 300 in + 400 out tokens = $0.001090 per call, on this set's 50% repeat mix.

| threshold | hit rate | false-hit rate | hard false hits | precision | $ saved / 1M requests |
|---|---|---|---|---|---|
| 0.70 | 100% | 60% | 30 | 62% | $872 |
| 0.72 | 100% | 56% | 28 | 64% | $850 |
| 0.74 | 98% | 48% | 24 | 67% | $796 |
| 0.76 | 96% | 46% | 23 | 68% | $774 |
| 0.78 | 96% | 36% | 18 | 73% | $719 |
| 0.80 | 96% | 34% | 17 | 74% | $708 |
| 0.82 | 90% | 28% | 14 | 76% | $643 |
| 0.84 | 82% | 20% | 10 | 80% | $556 |
| 0.86 | 74% | 10% | 5 | 88% | $458 |
| 0.88 | 56% | 8% | 4 | 88% | $349 |
| 0.90 | 50% | 8% | 4 | 86% | $316 |
| 0.92 | 32% | 4% | 2 | 89% | $196 |
| 0.94 | 20% | 4% | 2 | 83% | $131 |
| 0.96 | 10% | 2% | 1 | 83% | $65 |
| 0.98 | 2% | 2% | 1 | 50% | $22 |

## Best threshold per false-hit budget

- ≤ 0% false hits → no threshold in range
- ≤ 2% false hits → **0.96**: 10% of paraphrases hit, precision 83%
- ≤ 5% false hits → **0.92**: 32% of paraphrases hit, precision 89%
- ≤ 10% false hits → **0.86**: 74% of paraphrases hit, precision 88%

## Closest calls

Different questions that scored highest (would be wrong answers):

- 0.991  How do I convert Celsius to Fahrenheit? / How do I convert Fahrenheit to Celsius?
- 0.956  How long should I boil an egg for a soft yolk? / How long should I boil an egg for a hard yolk?
- 0.917  How do I sort a dictionary by value in Python? / How do I sort a dictionary by key in Python?
- 0.913  How do I remove duplicates from a list in Python? / How do I find duplicates in a list in Python?
- 0.861  What does HTTP status code 404 mean? / What does HTTP status code 500 mean?

Paraphrases that scored lowest (missed savings):

- 0.727  How do I remove duplicates from a list in Python? / Best way to dedupe a Python list?
- 0.757  How do I read a CSV file in pandas? / Load a CSV into a pandas DataFrame, how?
- 0.802  What are the symptoms of dehydration? / How can I tell if I'm dehydrated?
- 0.805  How can I improve my sleep quality? / Tips for sleeping better?
- 0.814  how do i exit vim / How do I quit the Vim editor?
