import assert from 'node:assert/strict'
import test from 'node:test'
import type { ElementDefinition } from 'cytoscape'
import { diffTopologyElements } from './topologySync.ts'

function node(id: string, label: string, x = 0, y = 0): ElementDefinition {
  return { group: 'nodes', data: { id, label }, position: { x, y } }
}
function edge(id: string, source: string, target: string, role = 'physical'): ElementDefinition {
  return { group: 'edges', data: { id, source, target, role } }
}

test('相同元素集合无差异', () => {
  const current = [node('n1', '核心', 10, 20), edge('e1', 'n1', 'n2')]
  const diff = diffTopologyElements(current, current.map((e) => ({ ...e, data: { ...e.data } })))
  assert.deepEqual(diff, { removeIds: [], add: [], updateData: [], updatePosition: [] })
})

test('识别新增、删除、数据变化与位置变化', () => {
  const current = [
    node('n1', '核心', 10, 20),
    node('n2', '旧接入', 30, 40),
    edge('e1', 'n1', 'n2', 'physical'),
  ]
  const desired = [
    node('n1', '核心-01', 12, 20),
    node('n3', '防火墙', 50, 60),
    edge('e1', 'n1', 'n3', 'logical'),
  ]
  const diff = diffTopologyElements(current, desired)
  assert.deepEqual(diff.removeIds, ['n2'])
  assert.deepEqual(diff.add.map((e) => e.data.id), ['n3'])
  assert.deepEqual(diff.updateData.map((u) => u.id), ['n1', 'e1'])
  assert.deepEqual(diff.updatePosition, [{ id: 'n1', x: 12, y: 20 }])
})

test('位置微小抖动不触发更新', () => {
  const current = [node('n1', '核心', 10, 20)]
  const desired = [node('n1', '核心', 10.005, 20.004)]
  assert.deepEqual(diffTopologyElements(current, desired).updatePosition, [])
})

test('100/500/1000 节点规模下仅输出变化元素', () => {
  for (const count of [100, 500, 1000]) {
    const current: ElementDefinition[] = []
    for (let i = 0; i < count; i++) current.push(node(`n${i}`, `设备${i}`, i * 10, 0))
    for (let i = 1; i < count; i++) current.push(edge(`e${i}`, `n${i - 1}`, `n${i}`))
    const desired = current.map((el) => ({ ...el, data: { ...el.data } }))
    desired.push(node('nNew', '新增设备', 0, 100))
    const start = Date.now()
    const diff = diffTopologyElements(current, desired)
    const elapsed = Date.now() - start
    assert.equal(diff.removeIds.length, 0)
    assert.equal(diff.updateData.length, 0)
    assert.equal(diff.updatePosition.length, 0)
    assert.deepEqual(diff.add.map((e) => e.data.id), ['nNew'])
    assert.ok(elapsed < 1000, `${count} 节点 diff 耗时 ${elapsed}ms 超过预期`)
  }
})
