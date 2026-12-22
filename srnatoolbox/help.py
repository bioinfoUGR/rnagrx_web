"""In-page help of the sRNAtoolbox pages, kept in one place.

INFO: short texts for the "i" pop-ups next to form fields and column titles ({% info "key" %} or the
`info` filter on a form field). HOWTO: the folded "How to read this" texts under results ({% howto "key" %}).
Each entry: (text, manual page). Texts follow srnatoolbox_py (cli/*.py, docs/srnabench_output.md); keep
them in step when the CLI changes. sRNAde form fields use the prefix "de_".
"""
MANUAL = "https://arn.ugr.es/toolbox_doc/"
BENCH_INPUT = "bench/#input-parameters-page"
BENCH_OUTPUT = "bench/#individual-job-output-page"
DE_INPUT = "de/#input"
DE_OUTPUT = "de/#results"

INFO: dict[str, tuple[str, str]] = {
    # sRNAbench settings
    "mirdb": ("The microRNA database used to name and count microRNAs. Only databases that include the chosen "
              "species can be selected; with your own FASTA files, mature microRNAs and hairpins are needed.",
              BENCH_INPUT),
    "protocol": ("The library kit decides which 3′ adapter is cut off and whether random or UMI nucleotides "
                 "are trimmed. With automatic detection sRNAbench guesses the protocol from the reads.",
                 BENCH_INPUT),
    "adapter": ("Your own 3′ adapter sequence, for kits that are not in the list.", BENCH_INPUT),
    "random_5p": ("Nucleotides at the 5′ end of the reads that the kit adds (random bases or UMIs); they are "
                  "trimmed before mapping.", BENCH_INPUT),
    "random_3p": ("Nucleotides before the 3′ adapter that the kit adds (random bases or UMIs); they are "
                  "trimmed before mapping.", BENCH_INPUT),
    "min_len": ("Reads shorter than this after adapter trimming are left out and counted as “too short”.",
                BENCH_INPUT),
    "max_len": ("Longer reads are left out. Leave empty for the sRNAbench default.", BENCH_INPUT),
    "min_rc": ("Sequences seen fewer times than this in a sample are left out before mapping. 1 keeps "
               "everything; 2 removes sequences seen once, many of them sequencing errors.", BENCH_INPUT),
    "mm": ("Mismatches allowed when reads are mapped to microRNAs, libraries and the genome. With seed "
           "alignment for microRNAs they are counted in the seed only.", BENCH_INPUT),
    "adapter_mm": ("Mismatches allowed when the 3′ adapter is searched in a read.", BENCH_INPUT),
    "min_adapter_length": ("The shortest piece of adapter at the 3′ end of a read that is still recognised "
                           "and cut off.", BENCH_INPUT),
    "low_complexity": ("Removes reads in which one nucleotide makes up 90 % or more of the sequence, such as "
                       "poly-A stretches.", BENCH_INPUT),
    "seed_expression": ("Adds tables that sum the microRNAs sharing the same seed sequence.", BENCH_INPUT),
    "keep_genome_better": ("By default, a read is not given to a transcript or genomic-region library when the "
                           "genome has it with fewer mismatches. Tick to keep such reads in the libraries.",
                           BENCH_INPUT),
    # sRNAde settings
    "de_column": ("The annotation column whose values form the groups. Edit the annotation on the sRNAbench "
                  "job page.", DE_INPUT),
    "de_method": ("DESeq2, edgeR and limma-voom test each pair of groups. With all three, a microRNA counts as "
                  "consensus hit when every method finds it significant.", DE_INPUT),
    "de_fdr": ("Highest false discovery rate (adjusted p-value) of a significant result.", DE_INPUT),
    "de_log2fc": ("Smallest absolute log2 fold change of a significant result; 1 means at least twice as "
                  "much in one group.", DE_INPUT),
    "de_count_type": ("How reads that map to several references are counted: shared out between them (RCadj), "
                      "or given entirely to the most expressed one.", DE_INPUT),
    "de_filter_mode": ("Which features are tested: weakly expressed ones are left out before the test, the "
                       "same for all methods.", DE_INPUT),
    "de_min_rc": ("Read count used by the expression filter.", DE_INPUT),
    # result columns
    "rpm": ("Reads per million: adjusted read count × 1,000,000 / reads in analysis of the sample "
            "(RPM_total_adj).", BENCH_OUTPUT),
    "rcadj": ("Adjusted read count: a read that maps to n references adds 1/n to each, so no read is counted "
              "twice.", BENCH_OUTPUT),
}

HOWTO: dict[str, tuple[str, str]] = {
    "samples": ("One row per sample. Adapter dimers, too short and in analysis are shares of the raw reads; "
                "microRNA is the share of the reads in analysis. Samples far below the median of the job are "
                "highlighted: a low share of reads in analysis or of microRNAs often means degraded RNA, a "
                "failed library or the wrong protocol.", BENCH_OUTPUT),
    "rna_classes": ("Share of the reads in analysis per RNA class, both strands. Profiling is "
                    "hierarchical: reads go to microRNAs first, then to the other classes, so each read counts "
                    "in one class. A low microRNA share with many "
                    "rRNA or tRNA fragments often points to degraded RNA.", BENCH_OUTPUT),
    "read_length": ("Share of the reads in analysis per length after adapter trimming. microRNAs give a peak "
                    "at 21–23 nt; a broad spread or a peak above 30 nt suggests RNA fragments (rRNA, tRNA "
                    "halves, piRNAs in some tissues).", BENCH_OUTPUT),
    "top_mirnas": ("Expression in RPM (adjusted reads per million reads in analysis), so samples of different "
                   "depth can be compared. Group means use the first annotation column.", BENCH_OUTPUT),
    "de_results": ("Each comparison is written A vs B, and the log2 fold change is A / B: positive means "
                   "higher in A. Significant: FDR below and |log2 fold change| at least the chosen thresholds. "
                   "Hover the Mean columns for what each method averages.", DE_OUTPUT),
    "de_volcano": ("Each dot is a microRNA: log2 fold change across, −log10 of the p-value up; "
                   "significant ones (by FDR and fold change) are coloured. Dots high and far to the side are "
                   "strongly and consistently changed.", DE_OUTPUT),
}

# Quality (mirnaQC) features: key "q_<feature>". Percentiles compare with the miSRA samples of the comparison set.
QUALITY_INFO: dict[str, str] = {
    "raw_reads": "Reads in the input file(s) of the sample (sequencing depth).",
    "reads_pct": "Share of the raw reads that remain after adapter trimming and the length and read-count filters, "
                 "i.e. the reads that are profiled.",
    "mirna_pct": "Share of the reads in analysis assigned to mature microRNAs (multi-mapping reads shared out).",
    "mirnas_detected": "Mature microRNAs with at least one read.",
    "mirnas_detected10": "Mature microRNAs with at least 10 reads; less sensitive to single reads than ≥ 1.",
    "dimers_pct": "Share of the raw reads that consist of adapter only (adapter dimers): high with low RNA input.",
    "ultrashort_pct": "Share of the raw reads shorter than 15 nt after trimming; mostly RNA fragments.",
    "short_pct": "Share of the reads in analysis of 15–17 nt: fragments rather than microRNAs.",
    "rrna_pct": "Share of the reads in analysis from rRNA (including mitochondrial rRNA); high values often mean "
                "degraded RNA.",
    "trna_pct": "Share of the reads in analysis from tRNA. Natural in some samples (tRNA fragments in serum, "
                "plasma, sperm), so it has no better or worse direction.",
    "unassigned_pct": "Share of the reads in analysis not assigned to any reference.",
    "no_adapter_pct": "Share of the raw reads in which no adapter was found. High values point to a wrong protocol or "
                      "adapter, or to reads that were trimmed already.",
    "reads_per_unique": "Reads in analysis per distinct sequence: high when a few sequences dominate.",
    "top1_pct": "Share of the microRNA reads taken by the most expressed microRNA.",
    "top5_pct": "Share of the microRNA reads taken by the 5 most expressed microRNAs.",
    "top20_pct": "Share of the microRNA reads taken by the 20 most expressed microRNAs.",
    "n50": "Fewest microRNAs that together hold 50 % of the microRNA reads; low values mean a few microRNAs dominate.",
    "n75": "Fewest microRNAs that together hold 75 % of the microRNA reads.",
    "n95": "Fewest microRNAs that together hold 95 % of the microRNA reads.",
    "peak_pct": "Share of the reads in analysis of 21–23 nt, the length of most microRNAs.",
    "length_mode": "The most frequent read length after trimming.",
    "umi_dup_pct": "Share of the adapter-trimmed reads removed as PCR duplicates (same UMI and sequence); only with "
                   "UMI kits.",
    "fragment_pct": "Of the reads of 15–24 nt, the share of 15–19 nt: shifts towards short reads when RNA is degraded.",
    "long_rna_pct": "Share of the reads in analysis from long RNAs (rRNA, mRNA, lncRNA, introns and others): "
                    "degradation fragments.",
    "lv3p_pct": "Share of the microRNA reads with a shorter or longer 3′ end than the reference. Raised by "
                "exonuclease activity in degraded samples.",
    "lv5p_pct": "Share of the microRNA reads with a different 5′ end than the reference.",
    "nucvar_pct": "Share of the microRNA reads with a nucleotide difference from the reference; a proxy of "
                  "sequencing and RT errors.",
    "nta_a_pct": "Share of the microRNA reads with a non-templated A added at the 3′ end (natural modification).",
    "nta_u_pct": "Share of the microRNA reads with a non-templated U added at the 3′ end (natural modification).",
    "mirna_antisense_pct": "Share of the microRNA reads on the opposite strand of the microRNA; high values point to "
                           "a library or strand problem.",
    "long_antisense_pct": "Share of the long-RNA fragment reads on the antisense strand.",
    "hemolysis": "log2 ratio of miR-451a (red blood cells) to miR-23a-3p (stable in plasma). Higher values mean "
                 "more hemolysis; meaningful for blood samples.",
    "genome_pct": "Share of the reads in analysis that map to the species genome without mismatch.",
    "bacteria_pct": "Share of the reads in analysis that do not map to the genome but to bacterial genomes.",
    "virus_pct": "Share of the reads in analysis that map to neither genome nor bacteria but to viral genomes.",
    "integrity": "Mean score (0 = worst, 100 = best) of short fragments, long-RNA fragments and microRNA 3′ and "
                 "5′ variants in the comparison set. Low values suggest degraded RNA.",
}
INFO.update({f"q_{k}": (v, BENCH_OUTPUT) for k, v in QUALITY_INFO.items()})

HOWTO.update({
    "quality": ("Each sample is compared with miSRA samples of the same species, microRNA reference and, if you "
                "choose it, sample type and protocol. The percentile P says how many samples of the comparison set "
                "have a lower value; colours are oriented so that green is the better and red the worse quarter, "
                "whichever direction is better for the feature. Values within a small margin of the median count "
                "as typical. Samples with 3 or more core features in the worst 10 % look failed; such samples are "
                "also left out of the comparison sets. Studies are weighted by 1/√samples so that large studies do "
                "not dominate. Values marked n/c come from other settings than the background and are not compared.",
                BENCH_OUTPUT),
    "sample_quality": ("Each feature of this sample against the comparison set: the score is 100 when the value is "
                       "better than all samples, 0 when worse than all. Hints appear when several features point to "
                       "the same cause, e.g. degraded RNA or contamination. Choose another sample type here if this "
                       "sample differs from the rest of the job.", BENCH_OUTPUT),
})
