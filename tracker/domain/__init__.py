"""Pure domain logic: no Django imports, no database, no I/O.

Everything here is a function of its arguments, which is why it can be tested
without a settings module or a migration. Ported from the TypeScript original's
`src/domain`, whose test suite came with it.
"""
