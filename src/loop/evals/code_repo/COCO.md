# shoplist

A small command-line shopping-list tool: reads a plain-text list, can merge duplicates, sort, hide
ticked items and show the due date.

    python -m shoplist groceries.txt --merge --sort

Run the tests from this folder (standard library only, no pytest):

    python -m unittest discover tests

House rules: keep it standard-library only; every new option gets a test.
