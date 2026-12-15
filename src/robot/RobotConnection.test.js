import test from 'node:test';
import assert from 'node:assert/strict';
import { createRobotConnection, MockRobotConnection, SdkRobotConnection, WebRtcRobotConnection } from './RobotConnection.js';

test('mock connection runs catalog robot commands and expands bounded loops', async () => {
  const connection = new MockRobotConnection();
  await assert.rejects(connection.run('robot.walk(1)'), /Connect the mock robot/);
  await connection.connect();
  const result = await connection.run('for _ in range(2):\n    robot.walk(1)');

  assert.deepEqual(result, { status: 'completed', commandsExecuted: 2, adapter: 'mock' });
  assert.equal(connection.executions[0].length, 2);
  await connection.run('robot.wait(1)');
  assert.equal(connection.executions[1][0].method, 'wait');
  await assert.rejects(connection.run('robot.waveleft("high")'), /Unknown robot command: waveleft/);
  const fourHundredCommands = 'for _ in range(20):\n'
    + '    for _ in range(20):\n'
    + '        robot.walk(1)';
  assert.deepEqual(
    await connection.run(fourHundredCommands),
    { status: 'completed', commandsExecuted: 400, adapter: 'mock' },
  );
  await assert.rejects(
    connection.run(`${fourHundredCommands}\nrobot.walk(1)`),
    /at most 400 expanded commands/,
  );
  await assert.rejects(
    connection.run('if robot.front_distance_m() < 1:\n    robot.walk(1)'),
    /Conditional programs require the authenticated G1 SDK backend/,
  );
});

test('SDK adapter wraps the existing API and rejects unsupported commands before sending', async () => {
  const requests = [];
  const connection = new SdkRobotConnection(async (...args) => {
    requests.push(args);
    return { status: 'connected', sdkAvailable: true };
  });

  await connection.connect('eth0');
  await connection.status();
  await connection.run('robot.walk(1)\nrobot.wait(1)\nrobot.say("Hello, G1", 1)\nrobot.getvolume()');
  await connection.run(
    'if robot.front_distance_m() < 1:\n'
    + '    robot.walk(1)\n'
    + 'else:\n'
    + '    robot.turn("left", 90)',
  );
  await connection.run(
    'obstacle_detected = True\n'
    + 'if obstacle_detected:\n'
    + '    robot.walk(1)\n'
    + 'else:\n'
    + '    robot.stand()',
  );
  await connection.run('robot.walk(1)', { prepareLocomotion: true });
  await connection.stop();
  await assert.rejects(connection.run('robot.kickleft("mid")'), /not supported by the SDK connection/);

  assert.deepEqual(requests.map(([url]) => url), [
    '/api/robot/connect',
    '/api/robot/status',
    '/api/run',
    '/api/run',
    '/api/run',
    '/api/run',
    '/api/stop',
  ]);
  assert.deepEqual(requests[1][1], { cache: 'no-store' });
  assert.deepEqual(JSON.parse(requests[0][1].body), { interface: 'eth0' });
  assert.deepEqual(JSON.parse(requests[2][1].body), {
    code: 'robot.walk(1)\nrobot.wait(1)\nrobot.say("Hello, G1", 1)\nrobot.getvolume()',
  });
  assert.match(JSON.parse(requests[3][1].body).code, /else:/);
  assert.equal(
    JSON.parse(requests[4][1].body).code,
    'obstacle_detected = True\nif obstacle_detected:\n    robot.walk(1)\nelse:\n    robot.stand()',
  );
  assert.deepEqual(JSON.parse(requests[5][1].body), {
    code: 'robot.walk(1)',
    prepare_locomotion: true,
  });
});

test('SDK adapter forwards published shared-motion references to the backend', async () => {
  const requests = [];
  const connection = new SdkRobotConnection(async (...args) => {
    requests.push(args);
    return { status: 'completed' };
  });
  await connection.run('robot.shared_motion("sm_0123456789abcdef")');

  assert.deepEqual(requests, [[
    '/api/run',
    { method: 'POST', body: JSON.stringify({ code: 'robot.shared_motion("sm_0123456789abcdef")' }) },
  ]]);
});

test('SDK adapter requests command events only when explicitly opted in', async () => {
  const requests = [];
  const connection = new SdkRobotConnection(async (...args) => {
    requests.push(args);
    return { status: 'completed' };
  });

  await connection.run('robot.turn("left", 90)', { includeCommandEvents: true });

  assert.deepEqual(JSON.parse(requests[0][1].body), {
    code: 'robot.turn("left", 90)',
    include_command_events: true,
  });
});

test('SDK adapter forwards concurrent arm and locomotion sequences', async () => {
  const requests = [];
  const connection = new SdkRobotConnection(async (...args) => {
    requests.push(args);
    return { status: 'completed' };
  });
  const code = 'with robot.concurrent():\n'
    + '    with robot.sequence():\n'
    + '        robot.shared_motion("sm_0123456789abcdef")\n'
    + '        robot.wait(1)\n'
    + '    with robot.sequence():\n'
    + '        robot.walktime(1.5)\n'
    + '        robot.turn("left", 90)';

  await connection.run(code);

  assert.equal(requests.length, 1);
  assert.equal(requests[0][0], '/api/run');
  assert.deepEqual(JSON.parse(requests[0][1].body), { code });
});

test('SDK status request can test LiDAR without running a robot command', async () => {
  const requests = [];
  const connection = new SdkRobotConnection(async (...args) => {
    requests.push(args);
    return {
      sdkAvailable: false,
      distanceSensor: {
        ready: true,
        distance_m: 0.8,
        age_ms: 40,
        frame_id: 'livox_frame',
      },
    };
  });

  const status = await connection.status();

  assert.equal(status.sdkAvailable, false);
  assert.equal(status.distanceSensor.ready, true);
  assert.deepEqual(requests.map(([url]) => url), ['/api/robot/status']);
  assert.deepEqual(requests[0][1], { cache: 'no-store' });
});

test('SDK connection exposes no-store telemetry and shared recording endpoints', async () => {
  const requests = [];
  const connection = new SdkRobotConnection(async (...args) => {
    requests.push(args);
    return { recordings: [] };
  });
  const recording = {
    name: 'Face wave',
    controller_version: 'legacy',
    command: 'robot.arm_action("face wave")',
    joint_names: ['left_hip_pitch_joint'],
    frames: [],
  };

  await connection.jointState();
  await connection.lowState();
  await connection.pose();
  await connection.recordings();
  await connection.saveRecording(recording);
  await connection.deleteRecording('capture-1');

  assert.deepEqual(requests.map(([url]) => url), [
    '/api/robot/joint-state',
    '/api/robot/low-state',
    '/api/robot/pose',
    '/api/robot/recordings',
    '/api/robot/recordings',
    '/api/robot/recordings/capture-1',
  ]);
  assert.deepEqual(requests[0][1], { cache: 'no-store' });
  assert.deepEqual(requests[1][1], { cache: 'no-store' });
  assert.deepEqual(requests[2][1], { cache: 'no-store' });
  assert.deepEqual(requests[3][1], { cache: 'no-store' });
  assert.deepEqual(JSON.parse(requests[4][1].body), recording);
  assert.deepEqual(requests[5][1], { method: 'DELETE' });
});

test('WebRTC adapter does not infer command support from an encoder alone', async () => {
  const sentCommands = [];
  const transport = {
    connect: async () => ({ status: 'connected' }),
    status: async () => ({ status: 'connected' }),
    run: async (commands) => {
      sentCommands.push(commands);
      return { status: 'completed' };
    },
    stop: async () => ({ status: 'stopping' }),
  };
  const connection = new WebRtcRobotConnection({
    transport,
    commandEncoders: { walk: (values) => ({ action: 'walk', values }) },
  });

  await assert.rejects(connection.run('robot.walk(1)'), /not supported by the WebRTC connection/);
  await assert.rejects(
    connection.run('flag = True\nif flag:\n    robot.walk(1)\nelse:\n    robot.stand()'),
    /cannot evaluate sensor or Boolean branches/,
  );
  assert.deepEqual(sentCommands, []);
});

test('connection factory exposes mock and SDK adapters and rejects unknown adapters', () => {
  assert.ok(createRobotConnection('mock') instanceof MockRobotConnection);
  assert.ok(createRobotConnection('sdk', { request: async () => ({}) }) instanceof SdkRobotConnection);
  assert.throws(() => createRobotConnection('unknown'), /Unknown robot connection adapter/);
});
