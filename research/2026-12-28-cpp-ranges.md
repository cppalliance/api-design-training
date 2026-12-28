# What goes wrong with C++ ranges

## The print statement that changes the answer

Suppose a program selects even numbers, updates the first number, then prints the selection. Why would a diagnostic added before the update change what gets printed?

```cpp
std::vector<int> values{1, 2, 4};
auto evens = values | std::views::filter([](int x) { return x % 2 == 0; });

if (debug)
    std::cout << evens.empty() << '\n';

values[0] = 6;
for (int x : evens)
    std::cout << x << ' ';
```

With a fresh view, the loop finds 6, 2, 4. With the diagnostic, a filter that cached its first match starts at 2 and prints 2, 4. The vector never reallocated. Every iterator still points to a valid element. The problem is that the first match moved and the search did not start over.

This example illustrates Nicolai Josuttis's central objection in [Healing the Filter View, P3329R0](https://wg21.link/p3329r0). A view looks like a question you can ask of the current data. In practice it can remember part of an earlier answer. It behaves neither like a snapshot nor like a fresh query.

That distinction runs through the complaints collected here. The syntax shows **which values the programmer wants**. It often hides **who owns them, when work happens, what gets remembered, and how often an element gets visited**. These details determine whether the code compiles, runs quickly or even produces a valid result.

This report distinguishes standard algorithms such as `std::ranges::sort` from lazy adaptors such as `std::views::filter`. It also separates original C++20 problems from later corrections, and measurements of the earlier range-v3 library from measurements of the standard library. The sources document failure modes, not their prevalence.

## 1. Josuttis's case against filter

### One optimization, several user-visible consequences

For a forward range, finding the first match may require scanning the whole input. Generic code expects repeated calls to `begin()` to be cheap. Remembering the first match satisfies that expectation. The cost shows up elsewhere:

- **Read-only code can fail to compile.** In C++20 and C++23, `const auto evens = values | std::views::filter(pred);` generally prevents even a read-only range-for. The view needs to update its cache. Making the loop variable `const` does not fix the view.
- **Two readers can race.** Two threads starting traversal of the same uncached filter object can both write its internal state, even if neither writes the vector. Sharing the source and sharing the view are different decisions.
- **A valid iterator can be logically stale.** The opening example skips a newly matching element. A different edit, such as vector reallocation, can invalidate the remembered iterator altogether. Keeping the vector object alive solves only one of those problems.
- **Observation changes subsequent behavior.** Logging the first element, testing emptiness or previewing results can prime the cache. Copying the view need not reproduce the warmed state. Two similar-looking debugging experiments can therefore disagree.

Josuttis reports that some projects have banned views over these concerns. His [paper](https://wg21.link/p3329r0) gives concrete technical reasons for the reaction. It does not measure adoption or establish how common such bans are.

### A move can invalidate the selection rule

In [Filter View Extensions for Safer Use, P3725R3](https://wg21.link/p3725r3), Josuttis takes a collection of city names, selects long names, reverses the selection and moves the strings into another vector. In abbreviated form:

```cpp
auto result = cities
    | std::views::filter(large)
    | std::views::reverse
    | std::views::as_rvalue
    | std::ranges::to<std::vector>();
```

Moving a string may leave it short enough to fail `large`. That matters because a reverse iterator can search backward to locate the element for dereference, then search backward again when advanced. The second search can now find a different element. A single visible loop can depend on the same match twice.

Josuttis reports memory corruption and a crash in his example. Those are possible manifestations of undefined behavior, not a guaranteed outcome. A moved-from string's contents are unspecified, so even changing a city name can change the symptom.

The same trap appears in simpler code that increments even numbers through a filter until they become odd. Under the C++20/23 filter rules, changing an element through a filter iterator so it fails the predicate risks undefined behavior even if a forward loop appears to work. Updating an unrelated field that preserves membership is a different case. See the [filter iterator wording](https://eel.is/c++draft/range.filter.iterator) for the evolving specification.

For the city task, reversing the original vector and testing each string immediately before moving it makes the order explicit:

```cpp
std::vector<std::string> result;
for (auto& city : cities | std::views::reverse)
    if (large(city))
        result.push_back(std::move(city));
```

Here the reverse iterator moves between vector positions. It never needs to rediscover a city by its former length. This is a useful distinction in the debate: one view remains useful after the troublesome composition is removed.

Josuttis explores trading multipass traversal for safer single-pass use, including `as_input` and changes to const iteration and mutation rules. The proposal is evidence of the design tradeoff. Its publication alone does not establish what a particular standard library implements.

## 2. Three lifetimes behind one return value

Consider a helper that returns the active records above a threshold:

```cpp
auto above(std::vector<int>& values, int limit) {
    return values | std::views::filter([&](int x) { return x > limit; });
}
```

The caller keeps the vector alive. The function still returns a broken view. The comparison happens later, after `limit` has died. Capturing `[limit]` fixes that dependency. Two more remain:

1. **Source lifetime.** The lvalue vector is borrowed. Changing the helper to load a local vector and return a filter over its name introduces another dangling reference. Even a by-value parameter is an lvalue when referred to by name.
2. **View lifetime.** A filter iterator can use its parent view to find the predicate and end position. Taking `.begin()` from a temporary filter and saving the iterator can leave it referring to a destroyed parent even while the vector is alive.

There are guardrails, but they operate at different boundaries. `std::ranges::find` on a temporary non-borrowed range returns `std::ranges::dangling` instead of exposing a potentially invalid iterator. Calling a member `.begin()` directly can bypass that protection. And a named view can outlive a reference captured inside its predicate. The type system cannot generally prove the capture safe.

The word *borrowed* itself confuses the issue. A [borrowed range](https://eel.is/c++draft/range.range) promises that iterator validity is independent of the lifetime of the range object. A span can have that property and still point into dead storage. Ownership of the backing memory is a separate question.

[P2415R2, What is a view?](https://wg21.link/p2415r2) corrected an early restriction: a temporary vector can now be owned by a pipeline through `owning_view`. Consequently `make_vector() | filter(pred)` can work while naming that vector locally and returning `v | filter(pred)` can dangle. The owning version can also be move-only. A refactoring intended purely to improve readability changes the contract.

## 3. Why one more pipe breaks compilation

These examples illustrate the difference between the expression a compiler may flag and the choice that caused it. Exact diagnostics vary by compiler and library.

- **“No matching operator `|`.”** Transform records into integer IDs, then filter with a predicate accepting a record. The pipe is where overload resolution fails. The earlier transform is where the element type changed. A similar failure occurs when a predicate requires a mutable reference but receives a const element or a computed value.
- **“No matching call to sort.”** A filtered vector still supports backward traversal, but finding its tenth match requires searching. It loses random access and generally loses constant-time size. `std::ranges::sort` requires random access and sortable elements. A transform producing values can preserve random access and still fail because its results cannot be written back.
- **“Cannot bind non-const lvalue reference.”** A range-for using `auto&` works on a vector, then fails after a transform starts returning values. Conversely, `auto` can copy ordinary elements and silently discard the intended edits. With proxy references, copying the proxy can still write through. Generic code has to distinguish the logical value from what dereference returns.
- **“Conflicting types for iterator.”** A range can end at a sentinel of a different type. A legacy algorithm or constructor taking two arguments of the same iterator type may reject `r.begin(), r.end()` even though range-for works. `views::common` can bridge some cases; it cannot manufacture random access or multipass traversal.
- **“Use of deleted copy constructor.”** A pipeline that starts owning a temporary vector can stop working with a helper that copies its argument. A move-only callable introduces a separate constraint: C++23 relaxed `transform_view` to accept movable callables, while filter predicates still have copyability requirements.
- **“The old sort accepted my type.”** A type with only `operator<` can work with classic sorting but fail the stronger ordering constraints of `std::ranges::less`. An explicit strict weak ordering or a projection onto an ordered key can express the actual requirement.

The library's [algorithm constraints](https://eel.is/c++draft/alg.sort), [iterator concepts](https://eel.is/c++draft/iterator.concepts) and [adaptor specifications](https://eel.is/c++draft/range.adaptors) explain these distinctions. The usability complaint is the distance between a domain mistake and the vocabulary needed to diagnose it.

For example, a programmer asking “why can't I filter these records?” may have to read through adaptor closures, invocability checks and implementation-specific iterator names. GCC's [concept diagnostic depth option](https://gcc.gnu.org/onlinedocs/gcc/C_002b_002b-Dialect-Options.html#index-fconcepts-diagnostics-depth) can reveal a deeper failure at the cost of more output. A smaller diagnostic experiment is to name the intermediate range and check what the next stage actually receives:

```cpp
using Input = std::ranges::range_reference_t<decltype(ids)>;
static_assert(std::predicate<decltype(keep), Input>);
```

This isolates the call mismatch. It cannot establish that a predicate gives stable answers, that a comparator obeys its ordering laws or that a reference will still be alive tomorrow. Some of the most consequential requirements are semantic and survive every compile-time check.

## 4. Compositions that compile but change the task

### Counting can consume the data

On a vector, `ranges::distance` is cheap. On a filtered vector it can run the predicate across the input. On an input stream it can consume the remaining records. A helper that counts first to reserve storage, then traverses again to fill it, can therefore be efficient, wasteful or wrong depending on its argument. A forward range promises repeatable traversal; an input range alone promises one pass. See [range operations](https://eel.is/c++draft/range.iter.ops) and [stream views](https://eel.is/c++draft/range.istream).

### Taking ten can search forever

`iota(0) | filter(pred) | take(10)` asks for ten matches. Putting `take(10)` first asks for matches among ten candidates. If the predicate stops succeeding, the former has no search bound. There is a subtler case: advancing past the last requested match can make the underlying filter start looking for one more before the counted iterator checks for completion. For an unbounded source this can hang even after the last desired value was printed. The issue follows from [counted iterator advancement](https://eel.is/c++draft/counted.iter.nav) and [filter advancement](https://eel.is/c++draft/range.filter.iterator).

### Flattening can turn a reusable range into a stream

`records | transform(get_values) | join` originally rejected a function returning a vector by value. [P2328R1](https://wg21.link/p2328r1) allowed the join to keep the current generated vector alive. This solves the immediate lifetime problem, but advancing to another inner vector can destroy the previous one. Saving references or expecting an independent second iterator becomes dangerous. Changing `get_values` from returning a reference to computing a result can break a downstream `reverse` without changing a single pipe.

### Splitting text used to discard the reason for using a view

Programmers splitting a string often want to pass each field directly to a parser such as `from_chars`. The original `split_view` hid the contiguous character storage behind a forward traversal interface. [P2210R2, Superior String Splitting](https://wg21.link/p2210r2), redesigned `split` to preserve contiguous fields for contiguous input and kept the older strategy as `lazy_split`. Old examples describing the limitation can mislead users of updated libraries. The new fields still depend on the original text.

### Constness answers two different questions

Making a view object const can prevent iteration, yet a const span of mutable integers can still let callers modify those integers. The first question is whether traversal changes the view's bookkeeping. The second is whether dereference permits writes to the elements. Josuttis's [P2276R0](https://wg21.link/p2276r0) discusses the corresponding surprise with `cbegin`. C++23's `views::as_const` addresses element access. It does not turn a cached traversal into a stateless one.

## 5. Where the time goes

### Recomputing an accepted value

[P3138R0, Views::cache_last](https://wg21.link/p3138r0), traces five integers through a square transform and an even filter. The output is 4 and 16. There are five predicate calls but **seven square calculations**. The filter dereferences the transform to decide whether to stop. The consumer dereferences it again to get the accepted value.

For a straightforward traversal of N inputs with M matches and one consumer read per match, that is N + M evaluations. Replace squaring with parsing a record and the cost becomes easier to appreciate. A loop with a named local result performs N parses. Moving the filter earlier is equivalent only if the selection can be made correctly from the original input.

Caching the most recent result saves recomputation but introduces state and can sacrifice multipass traversal. This is the mirror image of Josuttis's complaint: filter remembers a position people expect it to recompute, while transform recomputes a value people expect it to remember.

### Searching the same gap twice

In [Barry Revzin's traversal trace](https://brevzin.github.io/c++/2025/04/03/token-sequence-for/), a prefix of integers below 5 is filtered for evens. Forward traversal tests evenness four times. Adding `reverse` raises that to ten for the same two results in opposite order. Finding the end and revisiting matches account for the extra work. The mechanism behind Josuttis's moving-string failure also has a cost in a wholly read-only program.

### Generated code varies substantially

[Daniel Lemire](https://lemire.me/blog/2025/10/05/stdranges-may-not-deliver-the-performance-that-you-expect/) compared trimming strings with two boundary loops against `drop_while`, `reverse`, `drop_while`, `reverse`. His random strings contained no spaces, so the benchmark emphasizes the common fast path where the boundaries are already correct.

- LLVM 17 on Apple M4: 24 instructions per string for views versus 18 for the loops.
- GCC 15 on Intel Ice Lake: 70 versus 16.

These are instruction counts. They establish neither a corresponding elapsed-time ratio nor a compiler-only effect, since the processors also differ. Lemire also reports limiting ranges use in parts of simdjson after measuring regressions.

[C++ Stories](https://www.cppstories.com/2022/ranges-perf/) found essentially equal sorting performance for classic and ranges algorithms, with less favorable results for some compositions. This distinction matters: passing a whole container to an algorithm can produce the same work as passing two iterators. Building a chain of searches is a different experiment.

### Compilation, debug builds and code size

The strongest historical complaints involve range-v3. They explain the reputation, but applying their multipliers to modern standard ranges would be misleading.

- In [range-v3 issue 332](https://github.com/ericniebler/range-v3/issues/332), a user reported compilation rising from 1.5 to 9 seconds. Eric Niebler singled out the cost of emulating concepts before language support.
- [Aras Pranckevičius](https://aras-p.info/blog/2018/12/28/Modern-C-Lamentations/) measured a Pythagorean triples example at 2.92 seconds to build versus about 0.07 for simple C++. A precompiled header brought the ranges build to 2.24 seconds. The unoptimized ranges executable ran in 300 ms versus 1 ms optimized, and shrank from 219 KB to about 14 KB. That runtime comparison is between build modes of the same program.
- [Fluent C++](https://www.fluentcpp.com/2019/09/13/the-surprising-limitations-of-c-ranges-beyond-trivial-use-cases/) reported over 20 seconds for a range-v3 calendar example versus 2.4 for a different implementation. The author considered the delay sufficient to rule out production use.
- In the much smaller [C++20 sorting comparison](https://www.cppstories.com/2022/ranges-perf/), the ranges build took about 10% longer with both programs in C++20 mode. This is one small translation unit, not a project-wide estimate.

Parsing headers, instantiating nested types, checking constraints and optimizing iterator layers are separate costs. A precompiled header mostly addresses the first. Different lambdas create distinct types even when their bodies look identical. A pipeline returned from a widely included header can expose that work to many translation units. A release optimizer can erase much of the runtime machinery while leaving the developer paying for it on every rebuild.

## 6. What the complaints add up to

The most serious failures are the ones that survive review precisely because the local edit looks harmless: logging before an update, naming a temporary, returning a lazy result, changing a getter to return by value, or reversing a traversal. Each edit can change a promise somewhere else in the program.

The evidence supports three different judgments:

1. **Correctness:** Lifetime, cache validity and stable membership deserve the most attention. A program can return plausible incomplete results or access dead objects. Passing compilation and a small test provides little assurance here.
2. **Usability:** Some original composition failures have been corrected. The remaining burden is predicting which properties survive each operation. Terms such as input, forward, common, sized, borrowed and contiguous describe independent promises that a single word like “view” cannot convey.
3. **Performance:** Extra searches and repeated transforms are demonstrable. Their cost depends on the work inside the predicate or transform. Build time, debug speed, instruction count and optimized elapsed time answer different questions. The evidence does not support one slowdown factor for ranges.

The practical dividing line is whether the task depends on **exactly when and how often something happens**. A projection used to sort records by a field asks little of the reader. A pipeline that must parse once, move once, preserve selected references and remain reusable after edits asks the reader to reconstruct an execution schedule. In those cases, an explicit loop or a materialized intermediate result can state the contract more clearly than the shorter expression.

*2026-12-28 10:51 - GPT-6.3 Astra*
