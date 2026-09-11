/* Correlation matcher for small-area fingerprint frames.
 *
 * Why this exists
 * ---------------
 * NBIS is a minutiae matcher, and minutiae need area. Measured against a
 * genuine reference print run through our own pipeline:
 *
 *   full print       166k px  -> 77 minutiae
 *   176x176 window    31k px  -> 20
 *   96x96 window     9.2k px  ->  5
 *   176x54 window    9.5k px  ->  3     <- our sensor's shape
 *
 * So ~4 minutiae per frame is not a defect in our capture: a real print
 * windowed to our geometry yields the same. bozorth3 needs roughly 20, and
 * no amount of protocol work will conjure them out of this much finger.
 *
 * Small-sensor vendors do not use minutiae for this reason - they correlate
 * ridge patterns directly. This tests whether that separates genuine from
 * impostor on OUR data, before any of it goes near the driver.
 *
 * Method: high-pass to kill contact gradients, normalise to zero mean and
 * unit variance, then search translation and rotation for the best mean
 * product over the overlap. Score is that correlation, in [-1, 1].
 *
 * Usage: ncc_match frame.bin ...      (labels are the filename before '-')
 */

#include <glib.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define WIRE_LINES      176
#define PIXELS_PER_LINE 54
#define ROW_STRIDE      102
#define W               WIRE_LINES
#define H               PIXELS_PER_LINE
#define NPX             (W * H)

/* Search bounds. Presses on a small platen shift more than they rotate. */
#define MAX_DX    24
#define MAX_DY    12
#define MAX_ROT   15.0
#define ROT_STEP  1.0
#define N_ROT     ((int) (2 * MAX_ROT / ROT_STEP) + 1)

/* Overlap smaller than this is not evidence of anything. */
#define MIN_OVERLAP 1200

typedef struct
{
  gchar  *name;
  gchar  *label;
  gfloat *rot[N_ROT];   /* normalised, one per candidate rotation */
} Frame;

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

/* High-pass, then normalise to zero mean and unit variance. Contact pressure
 * varies hugely between presses; correlating raw levels would measure how
 * hard the finger was pressed, not whose finger it is. */
static void
condition (const guint16 *px, gfloat *out)
{
  const gint r = 6;
  gdouble sum = 0, sqsum = 0;

  for (gint y = 0; y < H; y++)
    for (gint x = 0; x < W; x++)
      {
        gint x0 = MAX (0, x - r), x1 = MIN (W - 1, x + r);
        gint y0 = MAX (0, y - r), y1 = MIN (H - 1, y + r);
        gint64 acc = 0;
        guint n = 0;

        for (gint yy = y0; yy <= y1; yy++)
          for (gint xx = x0; xx <= x1; xx++)
            {
              acc += px[yy * W + xx];
              n++;
            }
        out[y * W + x] = (gfloat) px[y * W + x] - (gfloat) acc / n;
      }

  for (gint i = 0; i < NPX; i++)
    sum += out[i];
  sum /= NPX;
  for (gint i = 0; i < NPX; i++)
    sqsum += (out[i] - sum) * (out[i] - sum);
  gdouble sd = sqrt (sqsum / NPX);

  if (sd < 1e-6)
    sd = 1.0;
  for (gint i = 0; i < NPX; i++)
    out[i] = (gfloat) ((out[i] - sum) / sd);
}

/* Rotate about the centre, bilinear, zero outside. The 3.26:1 sampling
 * anisotropy means a rotation in finger space is not a rotation in sample
 * space; angles are applied in sample space here, which is an approximation
 * but adequate for the small angles a press varies by. */
static void
rotate (const gfloat *src, gfloat *dst, gdouble deg)
{
  gdouble rad = deg * M_PI / 180.0;
  gdouble c = cos (rad), s = sin (rad);
  gdouble cx = W / 2.0, cy = H / 2.0;

  for (gint y = 0; y < H; y++)
    {
      for (gint x = 0; x < W; x++)
        {
          gdouble dx = x - cx, dy = y - cy;
          gdouble sx = c * dx + s * dy + cx;
          gdouble sy = -s * dx + c * dy + cy;
          gint x0 = (gint) floor (sx), y0 = (gint) floor (sy);
          gdouble fx = sx - x0, fy = sy - y0;

          if (x0 < 0 || y0 < 0 || x0 + 1 >= W || y0 + 1 >= H)
            {
              dst[y * W + x] = 0.0f;
              continue;
            }
          dst[y * W + x] = (gfloat) (
            src[y0 * W + x0] * (1 - fx) * (1 - fy) +
            src[y0 * W + x0 + 1] * fx * (1 - fy) +
            src[(y0 + 1) * W + x0] * (1 - fx) * fy +
            src[(y0 + 1) * W + x0 + 1] * fx * fy);
        }
    }
}

/* Best normalised correlation of b against a over translation and rotation. */
static gdouble
best_score (const Frame *a, const Frame *b)
{
  gdouble best = -1.0;

  for (gint ri = 0; ri < N_ROT; ri++)
    {
      const gfloat *bb = b->rot[ri];

      for (gint dy = -MAX_DY; dy <= MAX_DY; dy++)
        {
          gint ya0 = MAX (0, dy), ya1 = MIN (H, H + dy);

          for (gint dx = -MAX_DX; dx <= MAX_DX; dx++)
            {
              gint xa0 = MAX (0, dx), xa1 = MIN (W, W + dx);
              gint n = (xa1 - xa0) * (ya1 - ya0);
              gdouble acc = 0, na = 0, nb = 0;

              if (n < MIN_OVERLAP)
                continue;

              for (gint y = ya0; y < ya1; y++)
                {
                  const gfloat *pa = a->rot[N_ROT / 2] + y * W;
                  const gfloat *pb = bb + (y - dy) * W - dx;

                  for (gint x = xa0; x < xa1; x++)
                    {
                      gdouble va = pa[x], vb = pb[x];

                      acc += va * vb;
                      na += va * va;
                      nb += vb * vb;
                    }
                }
              if (na > 1e-9 && nb > 1e-9)
                {
                  gdouble s = acc / sqrt (na * nb);

                  if (s > best)
                    best = s;
                }
            }
        }
    }
  return best;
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
  if (argc < 3)
    {
      g_printerr ("usage: ncc_match frame.bin frame.bin ...\n");
      return 2;
    }

  guint n = 0;
  int first = 1;
  g_autofree gfloat *flat = NULL;

  /* A real flat-field reference - frames of the empty platen - is far better
   * than estimating the fixed pattern from the presses themselves, which
   * leaks finger content into the correction. */
  if (argc > 2 && g_str_equal (argv[1], "--base"))
    {
      gchar *contents = NULL;
      gsize len = 0;
      g_autoptr(GError) error = NULL;
      g_autofree guint16 *px = g_new0 (guint16, NPX);

      if (!g_file_get_contents (argv[2], &contents, &len, &error) || len < 17952)
        {
          g_printerr ("cannot read flat-field reference %s\n", argv[2]);
          return 2;
        }
      unpack_frame ((guint8 *) contents, px);
      g_free (contents);
      flat = g_new0 (gfloat, NPX);
      condition (px, flat);
      first = 3;
    }

  Frame *frames = g_new0 (Frame, argc - first);

  for (int i = first; i < argc; i++)
    {
      gchar *contents = NULL;
      gsize len = 0;
      g_autoptr(GError) error = NULL;
      g_autofree guint16 *px = g_new0 (guint16, NPX);
      g_autofree gfloat *base = g_new0 (gfloat, NPX);

      if (!g_file_get_contents (argv[i], &contents, &len, &error) || len < 17952)
        {
          g_printerr ("  skipping %s\n", argv[i]);
          g_free (contents);
          continue;
        }
      unpack_frame ((guint8 *) contents, px);
      g_free (contents);
      condition (px, base);

      if (flat)
        {
          gdouble sum = 0, sqsum = 0, sd;

          for (gint p = 0; p < NPX; p++)
            base[p] -= flat[p];
          for (gint p = 0; p < NPX; p++)
            sum += base[p];
          sum /= NPX;
          for (gint p = 0; p < NPX; p++)
            sqsum += (base[p] - sum) * (base[p] - sum);
          sd = sqrt (sqsum / NPX);
          if (sd < 1e-6)
            sd = 1.0;
          for (gint p = 0; p < NPX; p++)
            base[p] = (gfloat) ((base[p] - sum) / sd);
        }

      frames[n].name = g_path_get_basename (argv[i]);
      frames[n].label = label_of (frames[n].name);
      for (gint ri = 0; ri < N_ROT; ri++)
        {
          frames[n].rot[ri] = g_new0 (gfloat, NPX);
          rotate (base, frames[n].rot[ri], -MAX_ROT + ri * ROT_STEP);
        }
      n++;
    }

  /* Everything correlated at ~0.83 regardless of finger on the first run,
   * which is the signature of a fixed pattern common to every frame - sensor
   * offsets, not fingerprint. Estimate it as the mean across all frames and
   * remove it, so what remains is what differs between presses. */
  if (!flat)
  {
    g_autofree gfloat *mean = g_new0 (gfloat, NPX);

    for (guint i = 0; i < n; i++)
      for (gint p = 0; p < NPX; p++)
        mean[p] += frames[i].rot[N_ROT / 2][p] / n;

    for (guint i = 0; i < n; i++)
      {
        g_autofree gfloat *base = g_new0 (gfloat, NPX);
        gdouble sum = 0, sqsum = 0, sd;

        for (gint p = 0; p < NPX; p++)
          base[p] = frames[i].rot[N_ROT / 2][p] - mean[p];
        for (gint p = 0; p < NPX; p++)
          sum += base[p];
        sum /= NPX;
        for (gint p = 0; p < NPX; p++)
          sqsum += (base[p] - sum) * (base[p] - sum);
        sd = sqrt (sqsum / NPX);
        if (sd < 1e-6)
          sd = 1.0;
        for (gint p = 0; p < NPX; p++)
          base[p] = (gfloat) ((base[p] - sum) / sd);

        for (gint ri = 0; ri < N_ROT; ri++)
          rotate (base, frames[i].rot[ri], -MAX_ROT + ri * ROT_STEP);
      }
  }

  g_print ("== correlation matching, %u frames ==\n", n);
  g_print ("   search: dx +-%d, dy +-%d, rotation +-%.0f deg in %.0f deg steps\n\n",
           MAX_DX, MAX_DY, MAX_ROT, ROT_STEP);

  gdouble *scores = g_new0 (gdouble, (gsize) n * n);
  guint gen_n = 0, imp_n = 0;
  gdouble gen_sum = 0, imp_sum = 0;
  gdouble gen_min = 2, gen_max = -2, imp_min = 2, imp_max = -2;
  GArray *gen = g_array_new (FALSE, FALSE, sizeof (gdouble));
  GArray *imp = g_array_new (FALSE, FALSE, sizeof (gdouble));

  for (guint a = 0; a < n; a++)
    {
      for (guint b = a + 1; b < n; b++)
        {
          gdouble s = best_score (&frames[a], &frames[b]);
          gboolean same = g_str_equal (frames[a].label, frames[b].label);

          scores[a * n + b] = s;
          scores[b * n + a] = s;

          if (same)
            {
              gen_n++;
              gen_sum += s;
              gen_min = MIN (gen_min, s);
              gen_max = MAX (gen_max, s);
              g_array_append_val (gen, s);
            }
          else
            {
              imp_n++;
              imp_sum += s;
              imp_min = MIN (imp_min, s);
              imp_max = MAX (imp_max, s);
              g_array_append_val (imp, s);
            }
        }
    }

  /* Pairwise statistics understate real performance. Enrolment stores
   * several templates and verification succeeds if the probe matches ANY of
   * them, so the operative number is, per probe frame, the best score against
   * its own gallery versus the best against every other finger. */
  {
    gdouble *gbest = g_new0 (gdouble, n);
    gdouble *ibest = g_new0 (gdouble, n);

    for (guint a = 0; a < n; a++)
      {
        gbest[a] = -2;
        ibest[a] = -2;
        for (guint b = 0; b < n; b++)
          {
            gdouble sc;

            if (a == b)
              continue;
            sc = scores[a * n + b];
            if (g_str_equal (frames[a].label, frames[b].label))
              gbest[a] = MAX (gbest[a], sc);
            else
              ibest[a] = MAX (ibest[a], sc);
          }
      }

    gdouble worst_gen = 2, best_imp = -2;

    for (guint a = 0; a < n; a++)
      {
        worst_gen = MIN (worst_gen, gbest[a]);
        best_imp = MAX (best_imp, ibest[a]);
      }

    g_print ("  best-of-gallery per probe frame (%u frames):\n", n);
    g_print ("    own finger : worst %.3f\n", worst_gen);
    g_print ("    other finger: best %.3f\n", best_imp);

    guint reject = 0;

    for (gdouble t = 0.0; t <= 1.0; t += 0.005)
      {
        guint fa = 0, fr = 0;

        for (guint a = 0; a < n; a++)
          {
            if (ibest[a] >= t)
              fa++;
            if (gbest[a] < t)
              fr++;
          }
        if (fa == 0)
          {
            g_print ("    zero-false-accept threshold %.3f -> %u/%u frames "
                     "verify (%.0f%%)\n", t, n - fr, n,
                     100.0 * (n - fr) / n);
            reject = 1;
            break;
          }
      }
    if (!reject)
      g_print ("    no threshold achieves zero false accepts\n");

    /* Does enrolling more presses fix the rejections? Simulate galleries of
     * increasing size: the first k frames of a finger are the enrolled
     * templates, the rest are probes. The threshold is fixed at whatever
     * gives zero false accepts over every cross-finger comparison. */
    {
      gdouble t = best_imp + 0.001;

      g_print ("\n    at the zero-false-accept threshold %.3f:\n", t);
      for (guint k = 1; k <= 20; k++)
        {
          guint probes = 0, accepted = 0;

          for (guint a = 0; a < n; a++)
            {
              guint seen = 0;
              gboolean is_probe = TRUE;
              gdouble best = -2;

              /* frames of this label before a are the gallery */
              for (guint b = 0; b < n; b++)
                {
                  if (!g_str_equal (frames[a].label, frames[b].label))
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
                  if (b == a || !g_str_equal (frames[a].label, frames[b].label))
                    continue;
                  best = MAX (best, scores[a * n + b]);
                  seen++;
                }
              probes++;
              if (best >= t)
                accepted++;
            }
          if (probes)
            g_print ("      gallery of %u: %u/%u probes verify (%.0f%%)\n",
                     k, accepted, probes, 100.0 * accepted / probes);
        }
    }
    g_print ("\n");
    g_free (gbest);
    g_free (ibest);
  }

  g_print ("  genuine : %2u pairs, %.3f .. %.3f, mean %.3f\n",
           gen_n, gen_min, gen_max, gen_sum / MAX (gen_n, 1));
  g_print ("  impostor: %2u pairs, %.3f .. %.3f, mean %.3f\n",
           imp_n, imp_min, imp_max, imp_sum / MAX (imp_n, 1));

  /* The useful question is not whether the means differ but whether a
   * threshold exists that admits genuine presses while rejecting impostors.
   * Report the best achievable operating point honestly. */
  gdouble best_t = 0, best_acc = 0, far_at = 0, frr_at = 0;

  for (gdouble t = -0.2; t <= 1.0; t += 0.005)
    {
      guint ta = 0, fa = 0;

      for (guint i = 0; i < gen->len; i++)
        if (g_array_index (gen, gdouble, i) >= t)
          ta++;
      for (guint i = 0; i < imp->len; i++)
        if (g_array_index (imp, gdouble, i) >= t)
          fa++;

      gdouble tar = (gdouble) ta / MAX (gen->len, 1);
      gdouble farr = (gdouble) fa / MAX (imp->len, 1);
      gdouble acc = tar - farr;

      if (acc > best_acc)
        {
          best_acc = acc;
          best_t = t;
          far_at = farr;
          frr_at = 1.0 - tar;
        }
    }

  g_print ("\n  best operating point: threshold %.3f -> FAR %.1f%%, FRR %.1f%%\n",
           best_t, far_at * 100, frr_at * 100);
  if (imp_max < gen_min)
    g_print ("  CLEAN SEPARATION: every genuine pair outscores every impostor pair\n");
  else if (far_at < 0.01 && frr_at < 0.30)
    g_print ("  USABLE: a threshold gives under 1%% false accepts\n");
  else
    g_print ("  NOT USABLE as-is: the distributions overlap too much\n");

  return 0;
}
