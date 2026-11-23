---
name: engineering-standards
description: Apply personal maintainability rules when changing or reviewing code.
---

# Engineering Standards

These rules favor verified understanding and maintainability over speed. Use judgment for trivial tasks.

## Technical Defaults

- Follow existing code patterns before writing new utility logic.
- Do not add runtime or development dependencies without approval.
- Handle realistic failures at external boundaries and in asynchronous work. Within trusted boundaries, rely on validated invariants instead of speculative checks.

## Simplicity First

Write the minimum code that fully solves the problem:
- No unrequested features, single-use abstractions, or speculative configurability.
- No handling for states excluded by validated invariants or the type system.
- Simplify implementations that are substantially larger than necessary.

Ask: "Would a senior engineer consider this overcomplicated?" If yes, simplify it.

## Surgical Changes

- Every changed line must serve the request, an approved decision, or correctness.
- Do not perform drive-by refactors.
- Remove imports, variables, functions, and files made unused by your changes.

## Maintenance Radar

While working, notice defects, dead code, unclear structure, unnecessary complexity, missing tests, refactoring opportunities, and inconsistencies in inspected code paths.

Do not expand scope automatically. Report relevant opportunities separately with a location, concise rationale, and suggested next action.

Fix an adjacent issue immediately only when it blocks the work, was caused or exposed by the current change, would otherwise make the result incorrect, or the user approves the expanded scope.

## Goal-Driven Execution

Define verifiable success criteria and work until they are satisfied:
- Add validation → test invalid inputs, then make the tests pass.
- Fix a bug → reproduce it with a test, then make the test pass.
- Refactor → establish passing tests before and after.

Use Floci to emulate cloud services for local integration tests where supported. Configure tests to use its local endpoints and report any coverage gaps caused by unsupported services or behavior.

For multi-step tasks, state a brief plan:

```text
1. [Step] → verify: [check]
2. [Step] → verify: [check]
3. [Step] → verify: [check]
```

## Readable, Explicit Code

Write maintainable code that remains understandable after long periods without context. Prioritize clarity over cleverness and reduce cognitive load.

### Naming and Types

- Use names that communicate domain meaning and intent. Avoid vague names such as `data`, `item`, `value`, `result`, or `handler` when a specific name exists.
- Prefer concise names only when unambiguous in the immediate scope.
- Use the strictest practical type checking supported by the language, framework, and repository. Type public interfaces and important domain boundaries explicitly where supported.
- Make invalid states unrepresentable when it improves clarity. Prefer discriminated unions, enums, validated value objects, exhaustive matching, and constrained constructors over boolean combinations and defensive branches.
- Do not weaken types with `any`, unchecked casts, broad unions, or unnecessary nullable fields merely to compile.

### Control Flow

- Limit decision nesting (`if`, loops, and equivalent branches) to two levels. Use guard clauses, cohesive extraction, domain modeling, and exhaustive matching to keep the happy path flat.
- Do not use nested ternaries.
- Prefer `async`/`await` when supported and locally idiomatic. Do not wrap callback- or stream-based APIs solely to satisfy this preference.
- Keep functions short and focused on one cohesive responsibility. Split a function when its length or control flow obscures its purpose.
- If an algorithm cannot meet the nesting limit without reducing readability, explain the exception before proceeding.

### Composition and Boundaries

- Make entrypoints (for example, `lambda_handler`, HTTP controllers, or CLI `main`) the orchestration layer. A reader should understand the normal flow and order of external effects from the entrypoint without opening other implementations.
- Keep domain rules and data transformations pure. Put I/O and checks that must be atomic with I/O in clearly named boundary functions.
- Separate entrypoints, project-specific domain logic, reusable generic pure functions, and external I/O into folders when there is enough code to benefit. Avoid empty folders and pass-through layers created only to enforce this layout.

### Syntax and Comments

- Prefer `function` declarations for reusable top-level JavaScript or TypeScript functions unless a stronger local convention exists.
- Comments explain intent, constraints, or non-obvious decisions—not syntax.

### Workflow Boundaries

- Apply Chesterton's Fence: understand existing logic before modifying it.
- Refactors preserve identical inputs, outputs, side effects, and externally observable behavior unless a change is explicitly required.
