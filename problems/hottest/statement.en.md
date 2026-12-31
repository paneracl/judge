A weather station recorded the temperature on $n$ consecutive days.

Find the **highest** temperature and the day it occurred. If it occurred more than once, give the **first** of those days.

## Input

The first line contains the integer $n$ ($1 \le n \le 10^5$).

The second line contains $n$ integers $t_1, t_2, \ldots, t_n$ ($-50 \le t_i \le 50$), where $t_i$ is the temperature on day $i$.

## Output

One line with two integers: the highest temperature and the number of the day. Days are numbered from 1.

## Examples

| Input | Output |
|-------|--------|
| `5`<br>`18 25 31 22 27` | `31 3` |
| `5`<br>`20 33 33 12 33` | `33 2` |

## Scoring

- **Subtask 1 (30 points):** all temperatures are positive and different
- **Subtask 2 (30 points):** all temperatures are negative and different
- **Subtask 3 (40 points):** no additional constraints
