"""Realistic chat answers for HumanEval_0 (has_close_elements) in every language, run in the real
containers. Each answer is something a chat model actually produces: prose, several fences,
helpers above/below the target, extra imports, its own tests or main, reasoning/template tokens.
All of them are correct solutions and must pass; the region must contain only model code.
"""
import sys

from ceres import registry
from ceres.config import ExecCfg
from ceres.runner.container import ContainerRunner

THINK = "<think>\nLet me draft:\n```{tag}\nbroken draft (\n```\n</think>\n"
HARMONY = "<|channel|>analysis<|message|>We need pairs.<|end|><|start|>assistant<|channel|>final<|message|>"

ANSWERS = {
    "python": [
        """Here is the solution:

```python
import itertools
from typing import List


def _gap(a: float, b: float) -> float:
    return abs(a - b)


def has_close_elements(numbers: List[float], threshold: float) -> bool:
    \"\"\"Check pairs.\"\"\"
    return any(_gap(a, b) < threshold for a, b in itertools.combinations(numbers, 2))


if __name__ == "__main__":
    print(has_close_elements([1.0, 2.0], 0.5))
    assert has_close_elements([1.0, 1.1], 0.5)
```

Example:
```python
>>> has_close_elements([1.0, 2.8], 0.3)
False
```""",
        HARMONY + """```python
def has_close_elements(numbers: List[float], threshold: float) -> bool:
    s = sorted(numbers)
    return any(y - x < threshold for x, y in zip(s, s[1:]))
```<|return|>""",
    ],
    "go": [
        """```go
package has_close_elements_test

import (
    "math"
    "sort"
    "testing"
)

// absDiff returns |a-b|.
func absDiff(a, b float64) float64 {
    return math.Abs(a - b)
}

// has_close_elements checks neighbours after sorting.
func has_close_elements(numbers []float64, threshold float64) bool {
    s := append([]float64(nil), numbers...)
    sort.Float64s(s)
    type pair struct{ a, b float64 }
    for i := 1; i < len(s); i++ {
        p := pair{s[i-1], s[i]}
        if absDiff(p.a, p.b) < threshold {
            return true
        }
    }
    return false
}

func TestHasClose(t *testing.T) {
    if !has_close_elements([]float64{1, 1.1}, 0.5) {
        t.Fail()
    }
}

func main() {}
```""",
    ],
    "java": [
        """```java
import java.util.*;
import java.util.stream.*;

class Problem {
    private static float gap(float a, float b) {
        return Math.abs(a - b);
    }

    public static boolean hasCloseElements(ArrayList<Float> numbers, float threshold) {
        List<Float> s = numbers.stream().sorted().collect(Collectors.toList());
        for (int i = 1; i < s.size(); i++) {
            if (gap(s.get(i - 1), s.get(i)) < threshold) {
                return true;
            }
        }
        return false;
    }

    public static void main(String[] args) {
        System.out.println(hasCloseElements(new ArrayList<>(Arrays.asList(1.0f, 2.0f)), 0.5f));
    }
}
```""",
    ],
    "rust": [
        THINK.format(tag="rust") + """Solution:

```rust
use std::cmp::Ordering;

fn has_close_elements(numbers: Vec<f64>, threshold: f64) -> bool {
    let mut s = numbers.clone();
    s.sort_by(|a, b| a.partial_cmp(b).unwrap_or(Ordering::Equal));
    s.windows(2).any(|w| gap(w[0], w[1]) < threshold)
}

fn gap(a: f64, b: f64) -> f64 {
    (a - b).abs()
}

fn main() {
    println!("{}", has_close_elements(vec![1.0, 2.0], 0.5));
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn t() { assert!(has_close_elements(vec![1.0, 1.1], 0.5)); }
}
```""",
    ],
    "ruby": [
        """```ruby
require 'set'

def gap(a, b)
  (a - b).abs
end

def has_close_elements(numbers, threshold)
  sorted = numbers.sort

  sorted.each_cons(2) do |a, b|
    return true if gap(a, b) < threshold
  end

  false
end

puts has_close_elements([1.0, 2.0], 0.5)
```""",
    ],
    "racket": [
        """```racket
#lang racket

(define (gap a b) (abs (- a b)))

(define (has_close_elements numbers threshold)
  (define s (sort numbers <))
  (for/or ([a s] [b (if (null? s) '() (cdr s))])
    (< (gap a b) threshold)))

(module+ test
  (require rackunit)
  (check-true (has_close_elements (list 1.0 1.1) 0.5)))

(displayln (has_close_elements (list 1.0 2.0) 0.5))
```""",
    ],
    "d": [
        """```d
import std.algorithm : sort;
import std.math : abs;

float gap(float a, float b)
{
    return abs(a - b);
}

bool has_close_elements(float[] numbers, float threshold)
{
    auto s = numbers.dup;
    s.sort();

    foreach (i; 1 .. s.length)
        if (gap(s[i - 1], s[i]) < threshold)
            return true;
    return false;
}

unittest
{
    assert(has_close_elements([1.0, 1.1], 0.5));
}

void main() {}
```""",
    ],
}


def main(langs):
    r = ContainerRunner(ExecCfg())
    bad = 0
    for l in langs:
        lang = registry.languages.get(l)()
        t = registry.benchmarks.get("humaneval")().load(l, None, 1)[0][0]
        for k, raw in enumerate(ANSWERS[l]):
            a = lang.assemble(t, raw, "chat")
            if a["error"]:
                bad += 1
                print(f"BAD {l}#{k}: {a['error']}")
                continue
            res = r.execute(lang, a["program"], None)
            ok = res["build"]["ok"] and res["runs"] and res["runs"][0]["passed"]
            lines = a["program"].splitlines()
            lo, hi = a["region"]
            leaked = [x for x in lines[lo - 1:hi] if any(w in x for w in ("<think>", "<|", "TestHasClose", "fn main", "void main", "displayln", "puts ", "__main__"))]
            if not ok or leaked:
                bad += 1
                print(f"BAD {l}#{k}: build={res['build']['ok']} leaked={leaked}")
                print("   ", (res["build"]["stderr"] or (res["runs"][0]["stderr"] if res["runs"] else ""))[-700:])
                print("\n".join(f"{i + 1:3}{'>' if lo <= i + 1 <= hi else ' '} {x}" for i, x in enumerate(lines)))
            else:
                print(f"OK  {l}#{k}: region={a['region']} ({hi - lo + 1} lines of model code)")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:] or list(ANSWERS)))
