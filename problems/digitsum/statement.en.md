You are given a non-negative integer $n$. Compute the sum of its digits.

## Input

One line with the integer $n$ ($0 \le n \le 10^{18}$).

## Output

One integer: the sum of the digits of $n$.

## Example

| Input | Output |
|-------|--------|
| `472` | `13` |

Because $4 + 7 + 2 = 13$.

## Scoring

- **Subtask 1 (30 points):** $n$ has exactly three digits
- **Subtask 2 (30 points):** $n < 2^{31}$
- **Subtask 3 (40 points):** no additional constraints

> Careful: in C++, $n$ may not fit in an `int`.
