"""Public sources for the bench: where each comes from and what its licence allows.

Only sources whose licence allows reuse are listed. Both current ones are CC BY-SA 4.0:
label files made from them are adaptations, so they carry the same licence and the
attribution below, and are kept apart from Binggio's AGPL code (see bench/LICENSES.md).
This is not legal advice; check a new source's licence before adding it here.
"""

SOURCES = {
    'spider': {
        'name': 'Spider',
        'license': 'CC BY-SA 4.0',
        'homepage': 'https://yale-lily.github.io/spider',
        'attribution': ('Yu et al., 2018. Spider: A Large-Scale Human-Labeled Dataset for Complex and '
                        'Cross-Domain Semantic Parsing and Text-to-SQL Task. EMNLP 2018.'),
        'download': ('Download the Spider dataset from its homepage (a zip with tables.json and a '
                     'database folder of SQLite files) and unzip it into the downloads folder.'),
        'tables_files': ('tables.json',),
        'gives': 'primary keys and foreign keys for every database, checked by its annotators',
    },
    'bird': {
        'name': 'BIRD',
        'license': 'CC BY-SA 4.0',
        'homepage': 'https://bird-bench.github.io',
        'attribution': ('Li et al., 2023. Can LLM Already Serve as A Database Interface? A BIg Bench for '
                        'Large-Scale Database Grounded Text-to-SQLs. NeurIPS 2023.'),
        'download': ('Download the BIRD dev set (and the train set if wanted) from its homepage and '
                     'unzip it, including the inner databases zip, into the downloads folder.'),
        'tables_files': ('dev_tables.json', 'train_tables.json', 'tables.json'),
        'gives': ('primary and foreign keys, plus a description of every column and its values in '
                  'database_description/*.csv'),
    },
}
