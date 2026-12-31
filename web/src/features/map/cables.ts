// One lit tube per wire, bent on the graphics card so everything can move. All of them are one instanced draw.
import * as T from 'three'

const SEGMENTS = 44
const SIDES = 7
const ATTRIBUTES = [['q0', 4], ['q1', 3], ['q2', 3], ['q3', 3], ['qc', 3], ['qp', 4], ['ql', 3]] as const
type Name = (typeof ATTRIBUTES)[number][0]

/** `a` and `b` are the things it joins. The rest is its shape, and how far the user has pulled it. */
export type Cable<End> = {
  key: string
  a: End
  b: End
  color: T.Color
  radius: number
  /** Not drawn until a pulse runs along it. */
  ghost: boolean
  pa: T.Vector3
  pb: T.Vector3
  j1: T.Vector3
  j2: T.Vector3
  bend: T.Vector3
  bendSpeed: T.Vector3
  p: [T.Vector3, T.Vector3, T.Vector3, T.Vector3]
  phase: number
  grow: number
  growTo: number
  index: number
  gone: boolean
}

export function createCables() {
  const material = new T.MeshPhysicalMaterial({ color: '#fff', roughness: 0.42, clearcoat: 0.35, clearcoatRoughness: 0.35 })
  material.onBeforeCompile = (shader) => {
    shader.vertexShader = shader.vertexShader
      .replace(
        '#include <common>',
        '#include <common>\nattribute vec4 q0,qp;attribute vec3 q1,q2,q3,qc,ql;varying float vT;varying vec3 vQc,vQl;varying vec4 vQp;',
      )
      .replace(
        '#include <beginnormal_vertex>',
        `float t=position.z,u1=1.-t;vec3 P=u1*u1*u1*q0.xyz+3.*u1*u1*t*q1+3.*u1*t*t*q2+t*t*t*q3;
        vec3 TT=normalize(3.*u1*u1*(q1-q0.xyz)+6.*u1*t*(q2-q1)+3.*t*t*(q3-q2)+vec3(1e-4,0.,0.));
        vec3 SS=normalize(cross(TT,vec3(.03,.02,1.)));vec3 BB=cross(SS,TT);
        vec3 objectNormal=SS*position.x+BB*position.y;vT=t;vQc=qc;vQl=ql;vQp=qp;`,
      )
      .replace(
        '#include <begin_vertex>',
        `float dd=qp.y==0.?-1.:(qp.x-t)/qp.y;float sw=dd>=0.&&dd<=1.?1.-dd:0.;
        vec3 transformed=P+objectNormal*q0.w*(1.+sw*.55*min(qp.z,1.));`,
      )
    shader.fragmentShader = shader.fragmentShader
      .replace('#include <common>', '#include <common>\nvarying float vT;varying vec3 vQc,vQl;varying vec4 vQp;')
      .replace(
        '#include <color_fragment>',
        `float dq=vQp.y==0.?-1.:(vQp.x-vT)/vQp.y;float pk=dq>=0.&&dq<=1.?pow(1.-dq,1.35)*vQp.z:0.;
        if(vQp.w<0.&&pk<.01)discard;diffuseColor.rgb=vQc*abs(vQp.w);`,
      )
      .replace(
        '#include <emissivemap_fragment>',
        'totalEmissiveRadiance+=mix(vQl,vec3(1.),smoothstep(.9,1.,pk)*.55)*pk*4.2+vQc*max(0.,abs(vQp.w)-1.)*1.2;',
      )
  }

  const positions: number[] = []
  const uvs: number[] = []
  const indices: number[] = []
  for (let i = 0; i <= SEGMENTS; i++)
    for (let j = 0; j <= SIDES; j++) {
      const a = (j / SIDES) * Math.PI * 2
      positions.push(Math.cos(a), Math.sin(a), i / SEGMENTS)
      uvs.push(j / SIDES, i / SEGMENTS)
    }
  for (let i = 0; i < SEGMENTS; i++)
    for (let j = 0; j < SIDES; j++) {
      const a = i * (SIDES + 1) + j
      const b = a + SIDES + 1
      indices.push(a, a + 1, b, b, a + 1, b + 1)
    }

  /** A new geometry each time the set of cables changes: three.js keeps the first size of an instanced buffer. */
  const geometry = (count: number) => {
    const g = new T.InstancedBufferGeometry()
    g.setIndex(indices)
    g.setAttribute('position', new T.Float32BufferAttribute(positions, 3))
    g.setAttribute('normal', new T.Float32BufferAttribute(positions, 3))
    g.setAttribute('uv', new T.Float32BufferAttribute(uvs, 2))
    g.instanceCount = count
    const at = {} as Record<Name, T.InstancedBufferAttribute>
    for (const [name, size] of ATTRIBUTES) {
      at[name] = new T.InstancedBufferAttribute(new Float32Array(Math.max(1, count) * size), size).setUsage(T.DynamicDrawUsage)
      g.setAttribute(name, at[name])
    }
    return { g, at }
  }

  let current = geometry(0)
  const mesh = new T.Mesh(current.g, material)
  mesh.frustumCulled = false

  return {
    mesh,
    get at() {
      return current.at
    },
    rebuild<End>(cables: Iterable<Cable<End>>) {
      const list = [...cables]
      current.g.dispose()
      current = geometry(list.length)
      mesh.geometry = current.g
      list.forEach((c, i) => {
        c.index = i
        current.at.qc.setXYZ(i, c.color.r, c.color.g, c.color.b)
      })
    },
    flag() {
      for (const [name] of ATTRIBUTES) if (name !== 'qc') current.at[name].needsUpdate = true
    },
    dispose() {
      current.g.dispose()
      material.dispose()
    },
  }
}

export function bezier<End>(c: Cable<End>, t: number, out: T.Vector3) {
  const u = 1 - t
  const [a, b, d, e] = c.p
  return out
    .set(0, 0, 0)
    .addScaledVector(a, u * u * u)
    .addScaledVector(b, 3 * u * u * t)
    .addScaledVector(d, 3 * u * t * t)
    .addScaledVector(e, t * t * t)
}
