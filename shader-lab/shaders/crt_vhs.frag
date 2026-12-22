#version 100
precision mediump float;
varying mediump vec2 v_texcoord;
uniform sampler2D tex;
uniform mediump float u_time;
uniform mediump float u_amt;
uniform mediump float u_barrel;
uniform mediump float u_scan;
uniform mediump float u_noise;
uniform mediump float u_height;

float hash(vec2 p) {
    return fract(sin(dot(p, vec2(3.13, 7.71))) * 91.73);
}

void main() {
    vec2 cc = v_texcoord - vec2(0.5);
    float r2 = dot(cc, cc);
    float k = 1.0 + u_amt * u_barrel * (r2 * 1.1 - 0.10);
    vec2 uv = vec2(0.5) + cc * k;
    float lineY = floor(v_texcoord.y * u_height * 0.5);
    float tt = floor(u_time * 9.0);
    float tear = step(0.985, hash(vec2(lineY, tt))) * (hash(vec2(lineY, 7.0 + tt)) - 0.5);
    uv.x += u_amt * (0.004 * sin(uv.y * 24.0 + u_time * 3.2) + tear * 0.07);
    float inside = step(0.0, uv.x) * step(uv.x, 1.0) * step(0.0, uv.y) * step(uv.y, 1.0);
    vec2 cuv = clamp(uv, vec2(0.0), vec2(1.0));
    float bleed = u_amt * (0.004 + 0.014 * r2);
    vec3 col;
    col.r = texture2D(tex, clamp(cuv + vec2(bleed, 0.0), vec2(0.0), vec2(1.0))).r;
    col.g = texture2D(tex, cuv).g;
    col.b = texture2D(tex, clamp(cuv - vec2(bleed, 0.0), vec2(0.0), vec2(1.0))).b;
    float sl = 0.5 + 0.5 * sin(v_texcoord.y * u_height * 3.14159);
    col *= mix(1.0, 0.55 + 0.45 * sl, clamp(u_amt * u_scan, 0.0, 1.0));
    float ph = fract(v_texcoord.x * 320.0);
    vec3 grille = vec3(step(ph, 0.3333), step(0.3333, ph) * step(ph, 0.6667), step(0.6667, ph));
    col *= mix(vec3(1.0), 0.65 + 1.2 * grille, clamp(0.5 * u_amt * u_scan, 0.0, 1.0));
    float px = floor(v_texcoord.x * 320.0);
    float py = floor(v_texcoord.y * u_height);
    float n = hash(vec2(px + floor(fract(u_time) * 13.0) * 17.0, py + floor(fract(u_time * 1.7) * 11.0) * 13.0));
    col += (n - 0.5) * 0.22 * u_noise * u_amt;
    col *= 0.62 + 0.38 * clamp(1.0 - r2 * 1.5, 0.0, 1.0);
    col *= vec3(1.04, 1.0, 0.95);
    gl_FragColor = vec4(clamp(col * inside, 0.0, 1.0), 1.0);
}
