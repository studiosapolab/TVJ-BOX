#version 100
precision mediump float;
varying mediump vec2 v_texcoord;
uniform sampler2D tex;
uniform mediump float u_time;
uniform mediump float u_speed;
uniform mediump float u_twist;
uniform mediump float u_bulge;
uniform mediump float u_ripple;
uniform mediump float u_amt;
uniform mediump float u_aspect;

void main() {
    vec2 p = (v_texcoord - vec2(0.5)) * vec2(u_aspect, 1.0);
    float r = length(p);
    float ang = u_twist * u_amt * 1.6 * exp(-r * 3.2);
    float cs = cos(ang);
    float sn = sin(ang);
    vec2 q = vec2(p.x * cs - p.y * sn, p.x * sn + p.y * cs);
    float lens = 1.0 - u_bulge * u_amt * 0.72 * exp(-r * r * 16.0);
    q *= lens;
    q += 0.010 * u_ripple * u_amt * sin(q.yx * 42.0 + u_time * 4.5 * u_speed);
    vec2 uv = vec2(0.5) + q / vec2(u_aspect, 1.0);
    float inside = step(0.0, uv.x) * step(uv.x, 1.0) * step(0.0, uv.y) * step(uv.y, 1.0);
    vec3 col = texture2D(tex, clamp(uv, vec2(0.0), vec2(1.0))).rgb;
    gl_FragColor = vec4(col * inside, 1.0);
}
