"""EvalPerf drivers for MultiPL-E languages: call the task's function on pe_input.json.

The program keeps the MultiPL-E tests; a driver switches to the performance run when pe_input.json
is staged (measure runs only) and exits before any test runs. In correctness runs, when
plus_tests.json is staged, it first checks the EvalPlus cases (_evalplus_cases) and exits non-zero on
the first mismatch; the MultiPL-E tests run afterwards. JSON arguments are converted to the
function's parameter types by reflection (Go) or compile-time introspection (D); Racket takes the
JSON values as they are. `fits` checks on the host that an input converts losslessly, so a task
whose input cannot be expressed in the language's signature is skipped instead of crashing later.
"""
from __future__ import annotations

import math
import re

# ---------------------------------------------------------------- signature types
# AST: ("int",) ("float",) ("str",) ("bool",) ("any",) ("list", T) ("map", K, V) ("tuple", [T...]) ("opt", T)


class Unsupported(ValueError):
    pass


def _split_top(s: str) -> list[str]:
    out, depth, cur = [], 0, ""
    for ch in s:
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
        if ch == "," and depth == 0:
            out.append(cur.strip())
            cur = ""
        else:
            cur += ch
    if cur.strip():
        out.append(cur.strip())
    return out


def _parens(s: str, start: int) -> tuple[str, int]:
    """Contents of the balanced parenthesis opening at s[start] and the index after it."""
    depth = 0
    for i in range(start, len(s)):
        depth += {"(": 1, ")": -1}.get(s[i], 0)
        if depth == 0:
            return s[start + 1:i], i + 1
    raise Unsupported(f"unbalanced: {s}")


GO_SCALARS = {"int": ("int",), "int64": ("int",), "float64": ("float",), "string": ("str",), "bool": ("bool",),
              "interface{}": ("any",)}


def go_type(t: str):
    t = t.strip()
    if t in GO_SCALARS:
        return GO_SCALARS[t]
    if t.startswith("[]"):
        return ("list", go_type(t[2:]))
    if t.startswith("map["):
        depth, i = 0, 3
        for i in range(3, len(t)):
            depth += {"[": 1, "]": -1}.get(t[i], 0)
            if depth == 0:
                break
        return ("map", go_type(t[4:i]), go_type(t[i + 1:]))
    raise Unsupported(f"go type {t!r}")


def go_return(functype: str):
    """Return type of a go_signature functype; None when it is not convertible (then no EvalPlus cases)."""
    params, end = _parens(functype, functype.index("("))
    try:
        return go_type(functype[end:])
    except Unsupported:
        return None


def go_signature(header: str) -> tuple[str, str, list]:
    """'func f(a, b int, c []string) bool {' -> (name, 'func(a, b int, c []string) bool', [types])."""
    m = re.match(r"\s*func\s+(\w+)\s*\(", header)
    if not m:
        raise Unsupported(f"go header {header!r}")
    params, end = _parens(header, m.end() - 1)
    ret = header[end:].strip().rstrip("{").strip()
    types, pending = [], 0
    for p in _split_top(params):
        parts = p.split(None, 1)
        if len(parts) == 1:             # grouped: `a, b int` -> `a` takes the next type
            pending += 1
            continue
        t = go_type(parts[1])
        types += [t] * (pending + 1)
        pending = 0
    if pending:
        raise Unsupported(f"go params {params!r}")
    return m.group(1), f"func({params}) {ret}".rstrip(), types


D_SCALARS = {"long": ("int",), "int": ("int",), "float": ("float",), "double": ("float",), "string": ("str",),
             "bool": ("bool",)}


def d_type(t: str):
    t = t.strip()
    pos = 0
    if t.startswith(("Tuple!(", "Nullable!(")):
        inner, pos = _parens(t, t.index("("))
        base = ("tuple", [d_type(x) for x in _split_top(inner)]) if t.startswith("Tuple") else ("opt", d_type(inner))
    else:
        m = re.match(r"\w+", t)
        if not m or m.group(0) not in D_SCALARS:
            raise Unsupported(f"d type {t!r}")
        base, pos = D_SCALARS[m.group(0)], m.end()
    rest = t[pos:].strip()
    while rest:
        if rest.startswith("[]"):
            base, rest = ("list", base), rest[2:].strip()
            continue
        if rest.startswith("["):
            depth = 0
            for i, ch in enumerate(rest):
                depth += {"[": 1, "]": -1}.get(ch, 0)
                if depth == 0:
                    break
            base, rest = ("map", d_type(rest[1:i]), base), rest[i + 1:].strip()
            continue
        raise Unsupported(f"d type {t!r}")
    return base


def d_return(header: str):
    """Return type of a D header; None when it is not convertible (then no EvalPlus cases)."""
    name, _ = d_signature(header)
    try:
        return d_type(header[:re.search(rf"\b{re.escape(name)}\s*\(", header).start()])
    except Unsupported:
        return None


def d_signature(header: str) -> tuple[str, list]:
    """'long[] f(long[] a, Tuple!(long, long) b)' -> (name, [types])."""
    # the function name is the identifier before the first '(' that is not part of a template type
    depth, name_end = 0, None
    for i, ch in enumerate(header):
        if ch == "(" and depth == 0 and header[i - 1] != "!":
            name_end = i
            break
        depth += {"(": 1, ")": -1}.get(ch, 0)
    if name_end is None:
        raise Unsupported(f"d header {header!r}")
    name = re.search(r"(\w+)\s*$", header[:name_end]).group(1)
    params, _ = _parens(header, name_end)
    types = []
    for p in _split_top(params):
        pm = re.match(r"(.*\S)\s+\w+$", p)
        if not pm:
            raise Unsupported(f"d param {p!r}")
        types.append(d_type(pm.group(1)))
    return name, types


def fits(v, t) -> bool:
    k = t[0]
    if k == "any":
        return True
    if k == "int":
        return type(v) is int and -2**63 <= v < 2**63
    if k == "float":
        return type(v) in (int, float) and math.isfinite(v)
    if k == "str":
        return type(v) is str
    if k == "bool":
        return type(v) is bool
    if k == "list":
        return type(v) is list and all(fits(x, t[1]) for x in v)
    if k == "tuple":
        return type(v) is list and len(v) == len(t[1]) and all(fits(x, s) for x, s in zip(v, t[1]))
    if k == "opt":
        return v is None or fits(v, t[1])
    if k == "map":
        if type(v) is not dict:
            return False
        if t[1][0] == "int" and not all(re.fullmatch(r"-?\d+", key) and fits(int(key), t[1]) for key in v):
            return False
        if t[1][0] not in ("int", "str"):
            return False
        return all(fits(x, t[2]) for x in v.values())
    return False


def fits_call(calls, types) -> bool:
    return type(calls) is list and all(type(a) is list and len(a) == len(types) and all(fits(x, t) for x, t in zip(a, types))
                                       for a in calls)


# ---------------------------------------------------------------- Go
GO_HELPERS = r'''
func ceresConv(v interface{}, t ceresreflect.Type) ceresreflect.Value {
	switch t.Kind() {
	case ceresreflect.Interface:
		if v == nil {
			return ceresreflect.Zero(t)
		}
		return ceresreflect.ValueOf(ceresAny(v))
	case ceresreflect.Bool:
		return ceresreflect.ValueOf(v.(bool)).Convert(t)
	case ceresreflect.Int, ceresreflect.Int64:
		n, err := v.(ceresjson.Number).Int64()
		if err != nil {
			panic(err)
		}
		return ceresreflect.ValueOf(n).Convert(t)
	case ceresreflect.Float64:
		f, err := v.(ceresjson.Number).Float64()
		if err != nil {
			panic(err)
		}
		return ceresreflect.ValueOf(f).Convert(t)
	case ceresreflect.String:
		return ceresreflect.ValueOf(v.(string)).Convert(t)
	case ceresreflect.Slice:
		a := v.([]interface{})
		s := ceresreflect.MakeSlice(t, len(a), len(a))
		for i, e := range a {
			s.Index(i).Set(ceresConv(e, t.Elem()))
		}
		return s
	case ceresreflect.Map:
		o := v.(map[string]interface{})
		m := ceresreflect.MakeMapWithSize(t, len(o))
		for k, e := range o {
			var kv interface{} = k
			if t.Key().Kind() != ceresreflect.String {
				kv = ceresjson.Number(k)
			}
			m.SetMapIndex(ceresConv(kv, t.Key()), ceresConv(e, t.Elem()))
		}
		return m
	}
	panic("ceres: unsupported parameter type " + t.String())
}

func ceresAny(v interface{}) interface{} {
	switch x := v.(type) {
	case ceresjson.Number:
		if n, err := x.Int64(); err == nil {
			return int(n)
		}
		f, _ := x.Float64()
		return f
	case []interface{}:
		out := make([]interface{}, len(x))
		for i, e := range x {
			out[i] = ceresAny(e)
		}
		return out
	case map[string]interface{}:
		out := make(map[string]interface{}, len(x))
		for k, e := range x {
			out[k] = ceresAny(e)
		}
		return out
	}
	return v
}

func ceresLoad(path string, into interface{}) {
	f, err := ceresos.Open(path)
	if err != nil {
		panic(err)
	}
	defer f.Close()
	d := ceresjson.NewDecoder(f)
	d.UseNumber()
	if err := d.Decode(into); err != nil {
		panic(err)
	}
}

func ceresCall(fn ceresreflect.Type, args interface{}) []ceresreflect.Value {
	var out []ceresreflect.Value
	for j, e := range args.([]interface{}) {
		out = append(out, ceresConv(e, fn.In(j)))
	}
	return out
}

func ceresArgs(fn ceresreflect.Type) [][]ceresreflect.Value {
	var raw []interface{}
	ceresLoad("pe_input.json", &raw)
	calls := make([][]ceresreflect.Value, len(raw))
	for i, r := range raw {
		calls[i] = ceresCall(fn, r)
	}
	return calls
}

func ceresNum(v ceresreflect.Value) (float64, bool) {
	switch v.Kind() {
	case ceresreflect.Int, ceresreflect.Int8, ceresreflect.Int16, ceresreflect.Int32, ceresreflect.Int64:
		return float64(v.Int()), true
	case ceresreflect.Uint, ceresreflect.Uint8, ceresreflect.Uint16, ceresreflect.Uint32, ceresreflect.Uint64:
		return float64(v.Uint()), true
	case ceresreflect.Float32, ceresreflect.Float64:
		return v.Float(), true
	}
	return 0, false
}

func ceresIsInt(v ceresreflect.Value) bool {
	switch v.Kind() {
	case ceresreflect.Int, ceresreflect.Int8, ceresreflect.Int16, ceresreflect.Int32, ceresreflect.Int64:
		return true
	}
	return false
}

func ceresIn(x, ys ceresreflect.Value, tol float64) bool {
	for i := 0; i < ys.Len(); i++ {
		if ceresEq(x, ys.Index(i), tol, false) {
			return true
		}
	}
	return false
}

func ceresEq(a, b ceresreflect.Value, tol float64, unordered bool) bool {
	for a.IsValid() && a.Kind() == ceresreflect.Interface && !a.IsNil() {
		a = a.Elem()
	}
	for b.IsValid() && b.Kind() == ceresreflect.Interface && !b.IsNil() {
		b = b.Elem()
	}
	if !a.IsValid() || !b.IsValid() || a.Kind() == ceresreflect.Interface || b.Kind() == ceresreflect.Interface {
		return (!a.IsValid() || a.Kind() == ceresreflect.Interface) && (!b.IsValid() || b.Kind() == ceresreflect.Interface)
	}
	if ceresIsInt(a) && ceresIsInt(b) {
		return a.Int() == b.Int()
	}
	if x, ok := ceresNum(a); ok {
		y, ok := ceresNum(b)
		if !ok {
			return false
		}
		d := x - y
		if d < 0 {
			d = -d
		}
		if y < 0 {
			y = -y
		}
		return d == 0 || (tol > 0 && d <= tol+1e-7*y)
	}
	switch a.Kind() {
	case ceresreflect.Bool:
		return b.Kind() == ceresreflect.Bool && a.Bool() == b.Bool()
	case ceresreflect.String:
		return b.Kind() == ceresreflect.String && a.String() == b.String()
	case ceresreflect.Slice, ceresreflect.Array:
		if b.Kind() != ceresreflect.Slice && b.Kind() != ceresreflect.Array {
			return false
		}
		if unordered {
			for i := 0; i < a.Len(); i++ {
				if !ceresIn(a.Index(i), b, tol) {
					return false
				}
			}
			for i := 0; i < b.Len(); i++ {
				if !ceresIn(b.Index(i), a, tol) {
					return false
				}
			}
			return true
		}
		if a.Len() != b.Len() {
			return false
		}
		for i := 0; i < a.Len(); i++ {
			if !ceresEq(a.Index(i), b.Index(i), tol, false) {
				return false
			}
		}
		return true
	case ceresreflect.Map:
		if b.Kind() != ceresreflect.Map || a.Len() != b.Len() || a.Type().Key() != b.Type().Key() {
			return false
		}
		for _, k := range a.MapKeys() {
			bv := b.MapIndex(k)
			if !bv.IsValid() || !ceresEq(a.MapIndex(k), bv, tol, false) {
				return false
			}
		}
		return true
	}
	return false
}

// ceresPlus runs the EvalPlus cases; it returns a failure message, or "" when every case passes.
func ceresPlus(fn ceresreflect.Value) string {
	var raw struct {
		Cases [][]interface{} `json:"cases"`
	}
	ceresLoad("plus_tests.json", &raw)
	for n, c := range raw.Cases {
		got := fn.Call(ceresCall(fn.Type(), c[0]))[0]
		want := ceresConv(c[1], fn.Type().Out(0))
		tol, _ := c[2].(ceresjson.Number).Float64()
		if !ceresEq(got, want, tol, c[3].(bool)) {
			return "evalplus case " + ceresitoa(n) + " failed\n"
		}
	}
	return ""
}

func ceresitoa(n int) string {
	b, _ := ceresjson.Marshal(n)
	return string(b)
}
'''

GO_IMPORTS = '''import (
	"testing"
	ceresjson "encoding/json"
	ceresos "os"
	ceresreflect "reflect"
)
'''


def go_driver(pkg: str, entry: str) -> str:
    """Extra _test.go file in the program's package: TestMain runs the perf call or the normal tests."""
    return (f"package {pkg}\n\n{GO_IMPORTS}{GO_HELPERS}\n"
            "func TestMain(m *testing.M) {\n"
            '\tif _, err := ceresos.Stat("pe_input.json"); err == nil {\n'
            f"\t\tfn := ceresreflect.ValueOf({entry})\n"
            "\t\tfor _, args := range ceresArgs(fn.Type()) {\n\t\t\tfn.Call(args)\n\t\t}\n"
            "\t\tceresos.Exit(0)\n\t}\n"
            '\tif _, err := ceresos.Stat("plus_tests.json"); err == nil {\n'
            f"\t\tif msg := ceresPlus(ceresreflect.ValueOf({entry})); msg != \"\" {{\n"
            "\t\t\tceresos.Stderr.WriteString(msg)\n\t\t\tceresos.Exit(1)\n\t\t}\n\t}\n"
            "\tceresos.Exit(m.Run())\n}\n")


def go_startup(pkg: str, functype: str) -> str:
    return (f"package {pkg}\n\n{GO_IMPORTS}{GO_HELPERS}\n"
            "func TestMain(m *testing.M) {\n"
            f"\tceresArgs(ceresreflect.TypeOf(({functype})(nil)))\n"
            "\tceresos.Exit(0)\n}\n")


# ---------------------------------------------------------------- D
D_HELPERS = r'''
import std.json : JSONValue, JSONType, parseJSON;

private T ceresConv(T)(JSONValue v)
{
    import std.conv : to;
    import std.traits : isAssociativeArray, isDynamicArray, isFloatingPoint, isIntegral, isSomeString, KeyType, ValueType;
    import std.typecons : Nullable, isTuple;
    static if (is(T == bool))
        return v.type == JSONType.true_;
    else static if (isIntegral!T)
        return v.type == JSONType.uinteger ? cast(T) v.uinteger : cast(T) v.integer;
    else static if (isFloatingPoint!T)
        return v.type == JSONType.float_ ? cast(T) v.floating
            : v.type == JSONType.uinteger ? cast(T) v.uinteger : cast(T) v.integer;
    else static if (isSomeString!T)
        return v.str.to!T;
    else static if (is(T == Nullable!U, U))
        return v.type == JSONType.null_ ? T.init : T(ceresConv!U(v));
    else static if (isTuple!T)
    {
        T t;
        foreach (i, ref f; t.expand)
            f = ceresConv!(typeof(f))(v.array[i]);
        return t;
    }
    else static if (isAssociativeArray!T)
    {
        T r;
        foreach (k, e; v.object)
            r[k.to!(KeyType!T)] = ceresConv!(ValueType!T)(e);
        return r;
    }
    else static if (isDynamicArray!T)
    {
        alias E = typeof(T.init[0]);
        auto r = new E[v.array.length];
        foreach (i, e; v.array)
            r[i] = ceresConv!E(e);
        return r;
    }
    else
        static assert(0, "ceres: unsupported parameter type " ~ T.stringof);
}

private bool ceresEq(T)(T a, T b, double tol, bool unordered)
{
    import std.math : fabs;
    import std.traits : isAssociativeArray, isDynamicArray, isFloatingPoint, isIntegral, isSomeString;
    import std.typecons : Nullable, isTuple;
    static if (isIntegral!T || is(T == bool) || isSomeString!T)
        return a == b;
    else static if (isFloatingPoint!T)
        return a == b || (tol > 0 && fabs(cast(double) a - cast(double) b) <= tol + 1e-7 * fabs(cast(double) b));
    else static if (is(T == Nullable!U, U))
        return (a.isNull || b.isNull) ? (a.isNull && b.isNull) : ceresEq!U(a.get, b.get, tol, unordered);
    else static if (isTuple!T)
    {
        foreach (i, _; a.expand)
            if (!ceresEq(a[i], b[i], tol, false))
                return false;
        return true;
    }
    else static if (isAssociativeArray!T)
    {
        if (a.length != b.length)
            return false;
        foreach (k, v; a)
        {
            auto p = k in b;
            if (p is null || !ceresEq(v, *p, tol, false))
                return false;
        }
        return true;
    }
    else static if (isDynamicArray!T)
    {
        alias E = typeof(T.init[0]);
        if (unordered)
        {
            foreach (pair; [[a, b], [b, a]])
                foreach (x; pair[0])
                {
                    bool found;
                    foreach (y; pair[1])
                        if (ceresEq!E(x, y, tol, false)) { found = true; break; }
                    if (!found)
                        return false;
                }
            return true;
        }
        if (a.length != b.length)
            return false;
        foreach (i; 0 .. a.length)
            if (!ceresEq!E(a[i], b[i], tol, false))
                return false;
        return true;
    }
    else
        return a == b;
}

private string ceresPlus(alias F)()
{
    import std.conv : to;
    import std.file : readText;
    import std.traits : Parameters, ReturnType;
    import std.typecons : Tuple;
    alias A = Tuple!(Parameters!F);
    alias R = ReturnType!F;
    foreach (n, c; parseJSON(readText("plus_tests.json"))["cases"].array)
    {
        A a;
        foreach (i, ref x; a.expand)
            x = ceresConv!(typeof(x))(c.array[0].array[i]);
        R got = F(a.expand);
        if (!ceresEq!R(got, ceresConv!R(c.array[1]), ceresConv!double(c.array[2]), c.array[3].type == JSONType.true_))
            return "evalplus case " ~ n.to!string ~ " failed";
    }
    return null;
}

private auto ceresArgs(alias F)()
{
    import std.file : readText;
    import std.traits : Parameters;
    import std.typecons : Tuple;
    alias A = Tuple!(Parameters!F);
    A[] calls;
    foreach (c; parseJSON(readText("pe_input.json")).array)
    {
        A a;
        foreach (i, ref x; a.expand)
            x = ceresConv!(typeof(x))(c.array[i]);
        calls ~= a;
    }
    return calls;
}
'''


def d_driver(entry: str) -> str:
    """Appended to the program: a module constructor runs before the unittests and exits after the perf call."""
    return (D_HELPERS + "\nshared static this()\n{\n    import core.stdc.stdlib : exit;\n    import std.file : exists;\n"
            '    if (exists("pe_input.json"))\n    {\n'
            f"        foreach (a; ceresArgs!{entry}())\n            {entry}(a.expand);\n"
            "        exit(0);\n    }\n"
            '    if (exists("plus_tests.json"))\n    {\n'
            f"        auto msg = ceresPlus!{entry}();\n"
            "        if (msg !is null)\n        {\n            import std.stdio : stderr;\n"
            "            stderr.writeln(msg);\n            exit(1);\n        }\n    }\n}\n")


def d_startup(imports: str, header: str, entry: str) -> str:
    """The signature is declared without a body: only its parameter types are used, it is never called."""
    return f"{imports}\n{header.strip()};\n{D_HELPERS}\nvoid main()\n{{\n    ceresArgs!{entry}();\n}}\n"


# ---------------------------------------------------------------- Racket
RKT_HELPERS = '''(require (prefix-in ceres: json))
(define (ceres-conv v)
  (cond [(list? v) (map ceres-conv v)]
        [(hash? v) (for/hash ([(k x) (in-hash v)]) (values (symbol->string k) (ceres-conv x)))]
        [(eq? v 'null) #f]
        [else v]))
(define (ceres-args) (ceres-conv (call-with-input-file "pe_input.json" ceres:read-json)))
'''


RKT_PLUS = '''(define (ceres-eq a b tol unordered)
  (define (in x ys) (ormap (lambda (y) (ceres-eq x y tol #f)) ys))
  (cond [(and (number? a) (number? b))
         (or (= a b) (and (> tol 0) (<= (abs (- a b)) (+ tol (* 1e-7 (abs b))))))]
        [(and (list? a) (list? b))
         (if unordered
             (and (andmap (lambda (x) (in x b)) a) (andmap (lambda (y) (in y a)) b))
             (and (= (length a) (length b)) (andmap (lambda (x y) (ceres-eq x y tol #f)) a b)))]
        [(and (hash? a) (hash? b))
         (and (= (hash-count a) (hash-count b))
              (for/and ([(k v) (in-hash a)]) (and (hash-has-key? b k) (ceres-eq v (hash-ref b k) tol #f))))]
        [else (equal? a b)]))
'''


def racket_driver(entry: str) -> str:
    """Placed before the tests: JSON arrays are lists, objects become string-keyed hashes, null is #f."""
    return (f"\n{RKT_HELPERS}{RKT_PLUS}(when (file-exists? \"pe_input.json\")\n"
            f"  (for ([ceres-a (ceres-args)]) (apply {entry} ceres-a))\n  (exit 0))\n"
            "(when (file-exists? \"plus_tests.json\")\n"
            "  (for ([c (hash-ref (call-with-input-file \"plus_tests.json\" ceres:read-json) 'cases)] [n (in-naturals)])\n"
            f"    (unless (ceres-eq (apply {entry} (ceres-conv (first c))) (ceres-conv (second c)) (third c) (fourth c))\n"
            "      (eprintf \"evalplus case ~a failed\\n\" n)\n      (exit 1))))\n")


def racket_startup() -> str:
    return f"#lang racket\n{RKT_HELPERS}(void (ceres-args))\n"
