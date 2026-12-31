A cinema charges by age:

| Age | Price |
|-----|-------|
| under 12 | 5 euros |
| 12 to 64 inclusive | 9 euros |
| 65 and over | 6 euros |

Every Wednesday, all tickets are **2 euros cheaper**.

You are given a visitor's age and the day. Find how much they pay.

## Input

One line with two integers: the age $a$ ($1 \le a \le 120$) and the day $d$ ($1 \le d \le 7$), where 1 is Monday, 2 is Tuesday, 3 is Wednesday, …, 7 is Sunday.

## Output

One integer: the ticket price in euros.

## Examples

| Input | Output |
|-------|--------|
| `15 5` | `9` |
| `8 3` | `3` |

In the second example the day is Wednesday, so $5 - 2 = 3$.

## Scoring

- **Subtask 1 (40 points):** not a Wednesday, and the age is not close to a limit
- **Subtask 2 (30 points):** not a Wednesday
- **Subtask 3 (30 points):** it is a Wednesday
