/* Evaluate the shipping correlation matcher against recorded frames.
 *
 * This deliberately contains no matching logic of its own: it links
 * drivers/goodixspi_match.c, the same code the driver uses, so the accuracy
 * numbers we quote are the accuracy of what ships. An earlier version of
 * this tool had its own copy, which is exactly how you end up reporting
 * results for code nobody runs.
 *
 * Frames are labelled by the filename before the last '-', so
 * right-index-7.bin and right-index-12.bin are the same finger.
 *
 * Usage: ncc_match [--base clear.bin] frame.bin ...
 */

#include <glib.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "goodixspi_match.h"

#define WIRE_LINES      176
#define PIXELS_PER_LINE 54
#define ROW_STRIDE      102
#define W               WIRE_LINES
#define H               PIXELS_PER_LINE
#define NPX             (W * H)

static void
unpack_frame (const guint8 *raw, guint16 *out)
{
  for (guint line = 0; line < WIRE_LINES; line++)
    {
      const guint8 *row = raw + line * ROW_STRIDE;
      guint x = 0, pos = 0;

      while (x < PIXELS_PER_LINE)
        {
          if (PIXELS_PER_LINE - x == 2)
            {
              guint8 b0 = row[pos], b1 = row[pos + 1], b3 = row[pos + 3];

              out[(x + 0) * W + line] = ((guint16) (b0 & 0x0F) << 8) | b1;
              out[(x + 1) * W + line] = ((guint16) b3 << 4) | (b0 >> 4);
              x += 2;
              pos += 4;
            }
          else
            {
              guint8 b0 = row[pos], b1 = row[pos + 1], b2 = row[pos + 2];
              guint8 b3 = row[pos + 3], b4 = row[pos + 4], b5 = row[pos + 5];

              out[(x + 0) * W + line] = ((guint16) (b0 & 0x0F) << 8) | b1;
              out[(x + 1) * W + line] = ((guint16) b3 << 4) | (b0 >> 4);
              out[(x + 2) * W + line] = ((guint16) (b5 & 0x0F) << 8) | b2;
              out[(x + 3) * W + line] = ((guint16) b4 << 4) | (b5 >> 4);
              x += 4;
              pos += 6;
            }
        }
    }
}

static guint16 *
load_samples (const char *path)
{
  gchar *contents = NULL;
  gsize len = 0;
  g_autoptr(GError) error = NULL;
  guint16 *px;

  if (!g_file_get_contents (path, &contents, &len, &error) || len < 17952)
    {
      g_printerr ("  skipping %s\n", path);
      g_free (contents);
      return NULL;
    }
  px = g_new0 (guint16, NPX);
  unpack_frame ((guint8 *) contents, px);
  g_free (contents);
  return px;
}

static gchar *
label_of (const gchar *basename)
{
  const gchar *dash = strrchr (basename, '-');

  return dash ? g_strndup (basename, dash - basename) : g_strdup (basename);
}

int
main (int argc, char **argv)
{
  int first = 1;
  g_autofree guint16 *flat = NULL;
  guint n = 0;

  if (argc > 2 && g_str_equal (argv[1], "--base"))
    {
      flat = load_samples (argv[2]);
      if (!flat)
        {
          g_printerr ("cannot read flat-field reference %s\n", argv[2]);
          return 2;
        }
      first = 3;
    }

  if (first >= argc)
    {
      g_printerr ("usage: ncc_match [--base clear.bin] frame.bin ...\n");
      return 2;
    }

  guint cap = argc - first;
  GoodixSpiTemplate *tmpl = g_new0 (GoodixSpiTemplate, cap);
  gchar **names = g_new0 (gchar *, cap);
  gchar **labels = g_new0 (gchar *, cap);

  for (int i = first; i < argc; i++)
    {
      g_autofree guint16 *px = load_samples (argv[i]);

      if (!px)
        continue;
      goodixspi_match_condition (px, flat, &tmpl[n]);
      names[n] = g_path_get_basename (argv[i]);
      labels[n] = label_of (names[n]);
      n++;
    }

  if (n < 2)
    {
      g_printerr ("need at least two frames\n");
      return 1;
    }

  g_print ("== correlation matching, %u frames%s ==\n", n,
           flat ? ", flat-field corrected" : ", NO flat-field reference");

  g_autofree gdouble *scores = g_new0 (gdouble, (gsize) n * n);

  for (guint a = 0; a < n; a++)
    for (guint b = a + 1; b < n; b++)
      {
        gdouble s = goodixspi_match_score (&tmpl[a], &tmpl[b]);

        scores[a * n + b] = s;
        scores[b * n + a] = s;
      }

  /* Best-of-gallery is the statistic verification actually turns on. Per-pair
   * means do not separate genuine from impostor on this sensor - two presses
   * of one finger often share little skin - so quoting them would understate
   * a working configuration and overstate a broken one. */
  g_autofree gdouble *gbest = g_new0 (gdouble, n);
  g_autofree gdouble *ibest = g_new0 (gdouble, n);
  gdouble worst_gen = 2, best_imp = -2;

  for (guint a = 0; a < n; a++)
    {
      gbest[a] = -2;
      ibest[a] = -2;
      for (guint b = 0; b < n; b++)
        {
          if (a == b)
            continue;
          if (g_str_equal (labels[a], labels[b]))
            gbest[a] = MAX (gbest[a], scores[a * n + b]);
          else
            ibest[a] = MAX (ibest[a], scores[a * n + b]);
        }
      if (gbest[a] > -1.5)
        worst_gen = MIN (worst_gen, gbest[a]);
      if (ibest[a] > -1.5)
        best_imp = MAX (best_imp, ibest[a]);
    }

  g_print ("\n  best-of-gallery per probe frame:\n");
  g_print ("    own finger  : worst %.3f\n", worst_gen);
  g_print ("    other finger: best  %.3f\n", best_imp);

  gdouble t0 = best_imp + 0.001;
  guint verify = 0;

  for (guint a = 0; a < n; a++)
    if (gbest[a] >= t0)
      verify++;
  g_print ("    zero-false-accept threshold %.3f -> %u/%u frames verify (%.0f%%)\n",
           t0, verify, n, 100.0 * verify / n);

  /* Accept rate against enrolment size: the first k frames of a finger are
   * the enrolled gallery, later ones are probes. */
  g_print ("\n  accept rate versus enrolment size, threshold %.3f:\n", t0);
  for (guint k = 1; k <= 32; k++)
    {
      guint probes = 0, accepted = 0;

      for (guint a = 0; a < n; a++)
        {
          guint seen = 0;
          gdouble best = -2;
          gboolean is_probe = FALSE;

          for (guint b = 0; b < n; b++)
            {
              if (!g_str_equal (labels[a], labels[b]))
                continue;
              if (b == a)
                {
                  is_probe = (seen >= k);
                  break;
                }
              seen++;
            }
          if (!is_probe)
            continue;

          seen = 0;
          for (guint b = 0; b < n && seen < k; b++)
            {
              if (b == a || !g_str_equal (labels[a], labels[b]))
                continue;
              best = MAX (best, scores[a * n + b]);
              seen++;
            }
          probes++;
          if (best >= t0)
            accepted++;
        }
      if (probes >= 3)
        g_print ("    gallery of %2u: %2u/%2u probes verify (%3.0f%%)\n",
                 k, accepted, probes, 100.0 * accepted / probes);
    }

  /* Threshold margin. The zero-false-accept threshold above is derived from
   * the very impostors it is then validated against, which is circular and
   * optimistic: the next unseen finger may score higher. Report the cost of
   * buying margin, so the shipped threshold can sit above the observed
   * impostor maximum rather than on it. */
  {
    guint k = 25;

    g_print ("\n  margin: accept rate at gallery of %u versus threshold\n", k);
    for (gdouble t = 0.40; t <= 0.70001; t += 0.025)
      {
        guint probes = 0, accepted = 0, fa = 0;

        for (guint a = 0; a < n; a++)
          {
            guint seen = 0;
            gdouble best = -2;
            gboolean is_probe = FALSE;

            for (guint b = 0; b < n; b++)
              {
                if (!g_str_equal (labels[a], labels[b]))
                  continue;
                if (b == a)
                  {
                    is_probe = (seen >= k);
                    break;
                  }
                seen++;
              }
            if (!is_probe)
              continue;
            seen = 0;
            for (guint b = 0; b < n && seen < k; b++)
              {
                if (b == a || !g_str_equal (labels[a], labels[b]))
                  continue;
                best = MAX (best, scores[a * n + b]);
                seen++;
              }
            probes++;
            if (best >= t)
              accepted++;
          }

        for (guint a = 0; a < n; a++)
          for (guint b = a + 1; b < n; b++)
            if (!g_str_equal (labels[a], labels[b]) && scores[a * n + b] >= t)
              fa++;

        if (probes)
          g_print ("    threshold %.3f: %3.0f%% accept, %u impostor pairs over it\n",
                   t, 100.0 * accepted / probes, fa);
      }
  }

  /* Impostor tail: a single zero-false-accept count is a weak bound, so
   * report how much impostor evidence there actually is. */
  guint imp_pairs = 0;
  gdouble imp_sum = 0, imp_max = -2;

  for (guint a = 0; a < n; a++)
    for (guint b = a + 1; b < n; b++)
      if (!g_str_equal (labels[a], labels[b]))
        {
          imp_pairs++;
          imp_sum += scores[a * n + b];
          imp_max = MAX (imp_max, scores[a * n + b]);
        }

  g_print ("\n  impostor evidence: %u cross-finger pairs, mean %.3f, max %.3f\n",
           imp_pairs, imp_sum / MAX (imp_pairs, 1), imp_max);
  g_print ("  zero false accepts over %u pairs bounds FAR to roughly under %.1f%%,\n",
           imp_pairs, 100.0 * 3.0 / MAX (imp_pairs, 1));
  g_print ("  which is a ceiling, not a measurement: a usable claim needs\n");
  g_print ("  thousands of comparisons across many fingers and people.\n");

  return 0;
}
