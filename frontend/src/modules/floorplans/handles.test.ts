import assert from 'node:assert/strict'
import test from 'node:test'
import { applyHandleTargets, getResizeHandles } from './handles.ts'

test('墙体有两个端点手柄，拖动只改对应端点', () => {
  const points: Array<[number, number]> = [[100, 100], [400, 100]]
  const handles = getResizeHandles({ kind: 'wall', points })
  assert.equal(handles.length, 2)
  assert.deepEqual(handles.map((h) => h.point), [[100, 100], [400, 100]])
  const next = applyHandleTargets(points, handles[1].targets, [500, 120])
  assert.deepEqual(next, [[100, 100], [500, 120]])
  assert.deepEqual(points, [[100, 100], [400, 100]])
})

test('折线每个顶点都有手柄', () => {
  const points: Array<[number, number]> = [[100, 400], [260, 400], [400, 460]]
  const handles = getResizeHandles({ kind: 'polyline', points })
  assert.equal(handles.length, 3)
  assert.deepEqual(handles.map((h) => h.point), points)
  assert.deepEqual(applyHandleTargets(points, handles[1].targets, [260, 340]), [
    [100, 400], [260, 340], [400, 460],
  ])
})

test('房间有四个角点与四个边中点手柄（正向对角）', () => {
  const handles = getResizeHandles({ kind: 'room', points: [[100, 300], [400, 500]] })
  assert.equal(handles.length, 8)
  assert.deepEqual(handles.map((h) => h.key), ['c0', 'c1', 'c2', 'c3', 'et', 'eb', 'el', 'er'])
  assert.deepEqual(handles.map((h) => h.point), [
    [100, 300], [400, 300], [400, 500], [100, 500],
    [250, 300], [250, 500], [100, 400], [400, 400],
  ])
})

test('房间角点手柄分别落在正确的对角点上', () => {
  const handles = getResizeHandles({ kind: 'room', points: [[100, 300], [400, 500]] })
  const byKey = Object.fromEntries(handles.map((h) => [h.key, h]))
  assert.deepEqual(
    applyHandleTargets([[100, 300], [400, 500]], byKey.c1.targets, [450, 280]),
    [[100, 280], [450, 500]],
  )
  assert.deepEqual(
    applyHandleTargets([[100, 300], [400, 500]], byKey.c3.targets, [80, 520]),
    [[80, 300], [400, 520]],
  )
})

test('房间边手柄只移动对应的边，另一边保持不变', () => {
  const handles = getResizeHandles({ kind: 'room', points: [[100, 300], [400, 500]] })
  const byKey = Object.fromEntries(handles.map((h) => [h.key, h]))
  assert.deepEqual(
    applyHandleTargets([[100, 300], [400, 500]], byKey.et.targets, [250, 220]),
    [[100, 220], [400, 500]],
  )
  assert.deepEqual(
    applyHandleTargets([[100, 300], [400, 500]], byKey.el.targets, [60, 400]),
    [[60, 300], [400, 500]],
  )
})

test('房间反向对角（起点在右下）时边手柄仍作用正确', () => {
  const handles = getResizeHandles({ kind: 'room', points: [[400, 500], [100, 300]] })
  const byKey = Object.fromEntries(handles.map((h) => [h.key, h]))
  assert.deepEqual(applyHandleTargets([[400, 500], [100, 300]], byKey.et.targets, [250, 220]), [
    [400, 500], [100, 220],
  ])
  assert.deepEqual(applyHandleTargets([[400, 500], [100, 300]], byKey.er.targets, [450, 400]), [
    [450, 500], [100, 300],
  ])
})

test('文字与点位没有延展手柄', () => {
  assert.deepEqual(getResizeHandles({ kind: 'text', points: [[100, 100]] }), [])
  assert.deepEqual(getResizeHandles({ kind: 'marker', points: [[100, 100]] }), [])
})
