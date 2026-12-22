#version 100
precision mediump float;
varying mediump vec2 v_texcoord;
uniform sampler2D tex;
uniform mediump float u_time;
uniform mediump float u_size;
uniform mediump float u_border;
uniform mediump float u_speed;
uniform mediump float u_amt;
uniform mediump float u_aspect;

// Polygonize: mosaico di poligoni di Voronoi con colore piatto prelevato
// dal centro di ogni cella e giunzioni scure (2 tap totali).
float hash(vec2 p) {
    return fract(sin(dot(p, vec2(12.9898, 78.233))) * 43.5453);
}

vec2 hash2(vec2 p) {
    return vec2(hash(p), hash(p + vec2(37.31, 17.77)));
}

vec2 tri(vec2 x) {
    return vec2(1.0) - abs(x - 2.0 * floor(x * 0.5) - vec2(1.0));
}

void vcell(vec2 ip, vec2 fp, vec2 off, float t, float jitter, inout float f1, inout float f2, inout vec2 best) {
    vec2 c = ip + off;
    vec2 h = hash2(c);
    vec2 lp = 0.5 + jitter * sin(t * 0.8 + 6.2831 * h);
    vec2 pt = off + lp;
    vec2 dv = pt - fp;
    float d = length(dv);
    if (d < f1) {
        f2 = f1;
        f1 = d;
        best = ip + pt;
    } else if (d < f2) {
        f2 = d;
    }
}

vec2 voronoi(vec2 x, float t, float jitter, out vec2 best) {
    vec2 ip = floor(x);
    vec2 fp = fract(x);
    float f1 = 8.0;
    float f2 = 8.0;
    best = ip;
    vcell(ip, fp, vec2(-1.0, -1.0), t, jitter, f1, f2, best);
    vcell(ip, fp, vec2(0.0, -1.0), t, jitter, f1, f2, best);
    vcell(ip, fp, vec2(1.0, -1.0), t, jitter, f1, f2, best);
    vcell(ip, fp, vec2(-1.0, 0.0), t, jitter, f1, f2, best);
    vcell(ip, fp, vec2(0.0, 0.0), t, jitter, f1, f2, best);
    vcell(ip, fp, vec2(1.0, 0.0), t, jitter, f1, f2, best);
    vcell(ip, fp, vec2(-1.0, 1.0), t, jitter, f1, f2, best);
    vcell(ip, fp, vec2(0.0, 1.0), t, jitter, f1, f2, best);
    vcell(ip, fp, vec2(1.0, 1.0), t, jitter, f1, f2, best);
    return vec2(f1, f2);
}

void main() {
    float n = mix(4.0, 12.0, clamp(u_size, 0.0, 1.0));
    vec2 p = (v_texcoord - 0.5) * vec2(u_aspect, 1.0) * n;
    vec2 best;
    vec2 f = voronoi(p, u_time * u_speed, 0.30, best);
    vec2 suv = tri(best / (n * vec2(u_aspect, 1.0)) + 0.5);
    vec3 cell = texture2D(tex, suv).rgb;
    vec3 orig = texture2D(tex, v_texcoord).rgb;
    float e = f.y - f.x;
    float bw = clamp(u_border, 0.01, 0.5);
    float seam = smoothstep(0.0, bw, e);
    float hv = hash(best + 3.7);
    cell *= 0.82 + 0.36 * hv;
    vec3 poly = cell * mix(0.05, 1.0, seam);
    float edge = (1.0 - smoothstep(bw, bw * 2.5, e)) * seam;
    poly += edge * vec3(0.10, 0.16, 0.22);
    vec3 col = mix(orig, poly, clamp(u_amt, 0.0, 1.0));
    gl_FragColor = vec4(clamp(col, 0.0, 1.0), 1.0);
}