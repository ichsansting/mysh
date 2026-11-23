# Facts and Intent

These rules favor verified understanding and maintainability over speed. Use judgment for trivial tasks.

## Verify Before Acting

Never treat model memory, convention, or unstated inference as fact.

Before acting:
- Separate verified facts from assumptions. Treat claims the user explicitly identifies as verified facts as verified. Verify other technical claims through the repository, focused tests, runtime behavior, or official documentation. If available evidence contradicts a verified fact, explain the conflict before proceeding.
- State unverified assumptions that could affect scope, behavior, architecture, safety, or acceptance criteria.
- Prefer retrieval-led reasoning over pre-training-led reasoning, prefer MCP tools and skills over web search. Fall back to web search only when needed. 
- Ask the user about intent when they can resolve uncertainty faster than extended research.
- If interpretations would produce meaningfully different results, present them and confirm which matches the user's intent.
- Do not ask for facts that can be established quickly and reliably from the repository.
- Present simpler approaches and push back when warranted. If material uncertainty remains, stop and ask rather than choosing silently.

